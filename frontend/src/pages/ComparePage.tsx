import { useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { deleteReference, getComparison, getScores, listCompared, saveReference } from '../api/comparison'
import type { LessonComparison, ReferenceRead } from '../api/comparison'
import { ensureCached } from '../api/lab'
import { PassageJudge } from '../components/PassageJudge'
import { RunComparison } from '../components/RunComparison'
import type { RunColumn } from '../components/RunComparison'
import { changesMeaning, samePassage } from '../lib/disagreements'
import type { Disagreement } from '../lib/disagreements'

// What several models heard in the same lesson, and a person deciding what was really
// said where they differ.
export function ComparePage() {
  const { lessonId } = useParams()
  const navigate = useNavigate()
  const lessons = useQuery({ queryKey: ['comparison'], queryFn: listCompared })
  const id = lessonId === undefined ? lessons.data?.[0]?.lesson_id : Number(lessonId)
  const comparison = useQuery({
    queryKey: ['comparison', id],
    queryFn: () => getComparison(id as number),
    enabled: id !== undefined,
  })

  const error = lessons.error ?? comparison.error
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <div className="kt-card">
        <h2>השוואת מודלים</h2>
        {error && <p className="kt-error">{error.message}</p>}
        {lessons.data?.length === 0 && <p className="kt-meta">אין עדיין שיעור ששני מודלים תמללו.</p>}
        {lessons.data !== undefined && lessons.data.length > 0 && (
          <div className="kt-field" style={{ maxWidth: '40rem' }}>
            <label htmlFor="lesson-pick">שיעור</label>
            <select id="lesson-pick" value={id} onChange={(e) => navigate(`/pipeline/compare/${e.target.value}`)}>
              {lessons.data.map((lesson) => (
                <option key={lesson.lesson_id} value={lesson.lesson_id}>
                  {lesson.lesson_id} · {lesson.series_name_he} · {lesson.title_he ?? '—'} · {lesson.configs.length} מודלים
                  {lesson.references > 0 ? ` · נבדקו ${lesson.references}` : ''}
                </option>
              ))}
            </select>
          </div>
        )}
        <Scores />
      </div>
      {comparison.data && <Comparison key={comparison.data.lesson_id} view={comparison.data} />}
    </div>
  )
}

function Scores() {
  const { data, error } = useQuery({ queryKey: ['comparison', 'scores'], queryFn: getScores })
  if (error) return <p className="kt-error">{error.message}</p>
  if (!data) return <p className="kt-meta">טוען...</p>
  if (data.length === 0) return <p className="kt-meta">עדיין לא נבדקו קטעים.</p>
  return (
    <div style={{ marginTop: 'var(--kt-space-3)' }}>
      {data.map((score) => (
        <p key={score.config_name}>
          <bdi className="kt-time">{score.config_name}</bdi>: נכון ב־<bdi>{score.exact}</bdi> מתוך{' '}
          <bdi>{score.passages}</bdi> קטעים · שינוי משמעות ב־<bdi>{score.meaning_changed}</bdi> · <bdi>{score.errors}</bdi> שגיאות על <bdi>{score.words}</bdi> מילים
        </p>
      ))}
      <p className="kt-meta">רק מקומות שבהם המודלים נחלקו, בכל השיעורים שנבדקו. לא שיעור השגיאות בשיעור כולו.</p>
    </div>
  )
}

const spanOf = (reference: ReferenceRead) => ({ startMs: reference.start_ms, endMs: reference.end_ms })

function Comparison({ view }: { view: LessonComparison }) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['comparison'] })
  const cache = useMutation({ mutationFn: () => ensureCached(view.lesson_id), onSuccess: refresh })
  const save = useMutation({
    mutationFn: ({ place, text, id }: { place: Disagreement; text: string | null; id?: number }) =>
      saveReference(
        view.lesson_id,
        { start_ms: place.startMs, end_ms: place.endMs, before: place.before, after: place.after, text },
        id,
      ),
    onSuccess: refresh,
  })
  const remove = useMutation({ mutationFn: deleteReference, onSuccess: refresh })

  // By what the runs are, not by the object: saving refetches the lesson, and new columns
  // would compare it all again.
  const runsKey = view.runs.map((run) => run.transcription_id).join(',')
  const columns: RunColumn[] = useMemo(
    () =>
      view.runs.map((run) => ({
        key: String(run.transcription_id),
        title: run.config_name,
        details: <>תומלל ב־{Math.round(run.elapsed_s)} שנ'</>,
        segments: run.segments,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [runsKey],
  )
  const speakers = useMemo(
    () =>
      view.speakers.map((label, rank) => ({
        label,
        role: rank === 0 ? ('host' as const) : ('other' as const),
        index: rank === 0 ? null : rank,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [runsKey],
  )
  const savedFor = (place: Disagreement) => view.references.find((r) => samePassage(spanOf(r), place))

  if (!view.audio_cached) {
    return (
      <div className="kt-card">
        <p className="kt-meta">הקובץ אינו במטמון המקומי.</p>
        <button type="button" className="kt-btn" disabled={cache.isPending} onClick={() => cache.mutate()}>
          {cache.isPending ? 'מוריד...' : 'הורד מהדלי'}
        </button>
        {cache.error && <p className="kt-error">{cache.error.message}</p>}
      </div>
    )
  }
  return (
    <>
      <p className="kt-meta">
        {view.series_name_he} · <Link to={`/pipeline/lessons/${view.lesson_id}`}>{view.title_he ?? view.lesson_id}</Link>
      </p>
      <RunComparison
        lessonId={view.lesson_id}
        columns={columns}
        speakers={speakers}
        joinWithin={2}
        isSerious={(place) => changesMeaning(place.texts, view.meaning_words)}
        isDone={(place) => savedFor(place) !== undefined}
        renderPlace={(place, goOn) => {
          const saved = savedFor(place)
          return (
            <>
              <PassageJudge
                key={`${place.group}-${saved?.id ?? 'new'}`}
                place={place}
                names={columns.map((column) => column.title)}
                saved={saved}
                busy={save.isPending || remove.isPending}
                onSave={(text) => save.mutate({ place, text, id: saved?.id }, { onSuccess: goOn })}
                onDelete={() => saved && remove.mutate(saved.id)}
              />
              {(save.error ?? remove.error) && <p className="kt-error">{(save.error ?? remove.error)?.message}</p>}
            </>
          )
        }}
      />
    </>
  )
}
