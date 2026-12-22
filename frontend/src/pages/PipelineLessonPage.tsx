import { useMemo } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ensureCached } from '../api/lab'
import { getLessonView } from '../api/pipeline'
import type { DiarizationRead, DiarizationTurn, LessonPipelineView, SegmentRead, TranscriptRead } from '../api/pipeline'
import { AudioPlayer } from '../components/AudioPlayer'
import { CheckStatusBadge } from '../components/CheckStatusBadge'
import { JumpControls } from '../components/JumpControls'
import { SourceLink } from '../components/SourceLink'
import { TimedList } from '../components/TimedList'
import { PlaybackProvider, usePlayback } from '../contexts/PlaybackContext'
import { offsetStats } from '../lib/clipOffsets'
import { formatTime } from '../lib/formatTime'

// One lesson's stored diarization and transcript against its audio: what the pilot's
// ear check (m1-transcripts-plan.md §8.2) listens through.

const PROBLEMS: Record<string, string> = {
  timestamps: 'חותמות זמן',
  repetition: 'חזרה',
  empty: 'ריק',
  word_rate: 'קצב מילים',
  gap: 'דיבור ללא תמלול',
}

interface SpeakerInfo {
  label: string
  title: string
  main: boolean
}

// Speakers by share of speech: the first is almost always the rabbi.
function speakerInfo(diarization: DiarizationRead | null | undefined): Map<string, SpeakerInfo> {
  return new Map(
    (diarization?.speakers ?? []).map((s, rank) => [
      s.speaker,
      {
        label: `דובר ${rank + 1}`,
        title: `${s.speaker} · ${Math.round(s.share * 100)}% מהדיבור · ${s.turns} תורות`,
        main: rank === 0,
      },
    ]),
  )
}

function SpeakerChip({ info, extra }: { info: SpeakerInfo | undefined; extra?: string }) {
  if (!info) return <span className="kt-chip kt-chip--speaker">ללא דובר</span>
  // <bdi>: a label ending in a digit next to a number ("דובר 5", "1%") otherwise
  // reorders into "51% דובר".
  return (
    <span className={`kt-chip kt-chip--speaker ${info.main ? 'kt-chip--host' : 'kt-chip--other'}`} title={info.title}>
      <bdi>{info.label}</bdi>
      {extra && <> · <bdi>{extra}</bdi></>}
    </span>
  )
}

export function PipelineLessonPage() {
  const id = Number(useParams().lessonId)
  const [searchParams, setSearchParams] = useSearchParams()
  const transcriptParam = searchParams.get('transcript')
  const transcriptId = transcriptParam ? Number(transcriptParam) : undefined
  const queryClient = useQueryClient()

  const { data: view, error } = useQuery({
    queryKey: ['pipeline', 'lesson', id, transcriptId],
    queryFn: () => getLessonView(id, transcriptId),
  })
  const cache = useMutation({
    mutationFn: () => ensureCached(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['pipeline', 'lesson', id] }),
  })

  if (error) return <p className="kt-error">{error.message}</p>
  if (!view) return <p className="kt-meta">טוען...</p>

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <LessonHeader
        view={view}
        onPickTranscript={(t) => setSearchParams(t === undefined ? {} : { transcript: String(t) }, { replace: true })}
      />
      {view.audio_cached ? (
        <PlaybackProvider src={`/api/lab/lessons/${id}/audio`}>
          <Review view={view} />
        </PlaybackProvider>
      ) : (
        <div className="kt-card">
          <p className="kt-meta">הקובץ אינו במטמון המקומי.</p>
          <button type="button" className="kt-btn" disabled={cache.isPending} onClick={() => cache.mutate()}>
            {cache.isPending ? 'מוריד...' : 'הורד מהדלי'}
          </button>
          {cache.error && <p className="kt-error">{cache.error.message}</p>}
        </div>
      )}
    </div>
  )
}

function LessonHeader({
  view,
  onPickTranscript,
}: {
  view: LessonPipelineView
  onPickTranscript: (id: number | undefined) => void
}) {
  const t = view.transcript
  const openHolds = view.holds.filter((h) => h.resolved_at === null)
  return (
    <div className="kt-card">
      <p className="kt-meta">
        <Link to="/pipeline/manifests/pilot">הפיילוט</Link> · {view.series_name_he}
      </p>
      <h2>
        <span className="kt-time">{view.lesson_id}</span> {view.title_he ?? ''}
      </h2>
      <p className="kt-meta">
        {view.date && <>{new Date(view.date).toLocaleDateString('he-IL')} · </>}
        <SourceLink url={view.url} />
      </p>
      {openHolds.map((h) => (
        <p key={h.id} className="kt-error">
          מוחזק ({h.reason}){h.note ? `: ${h.note}` : ''}
        </p>
      ))}
      {view.transcripts.length > 0 && (
        <div className="kt-field" style={{ marginTop: 'var(--kt-space-3)', maxWidth: '32rem' }}>
          <label htmlFor="transcript-pick">תמלול</label>
          <select
            id="transcript-pick"
            value={t?.id ?? ''}
            onChange={(e) => {
              const picked = view.transcripts.find((x) => x.id === Number(e.target.value))
              onPickTranscript(picked?.is_active ? undefined : picked?.id)
            }}
          >
            {view.transcripts.map((x) => (
              <option key={x.id} value={x.id}>
                #{x.id} · {x.config_name} · {x.check_status} · {new Date(x.created_at).toLocaleString('he-IL')}
                {x.is_active ? ' · פעיל' : ''}
              </option>
            ))}
          </select>
        </div>
      )}
      {t && (
        <p className="kt-meta" style={{ marginTop: 'var(--kt-space-3)' }}>
          <CheckStatusBadge status={t.check_status} /> · {t.segments.length} קטעים · {Math.round(t.words_per_minute)}{' '}
          מילים לדקה · תומלל ב־{Math.round(t.elapsed_s)} שנ'
          {view.diarization && (
            <>
              {' '}
              · {view.diarization.speakers.length} דוברים, {view.diarization.turns.length} תורות · זוהו ב־
              {Math.round(view.diarization.elapsed_s)} שנ'
            </>
          )}
        </p>
      )}
      {t?.stale && <p className="kt-error">התמלול נעשה מזיהוי דוברים ישן; השיעור זוהה מחדש מאז.</p>}
      {!t && <p className="kt-meta">{view.diarization ? 'עדיין לא תומלל.' : 'עדיין לא עבר זיהוי דוברים.'}</p>}
    </div>
  )
}

function Review({ view }: { view: LessonPipelineView }) {
  const t = view.transcript
  const speakers = useMemo(() => speakerInfo(view.diarization), [view.diarization])
  const markedStarts = useMemo(() => {
    if (!t) return []
    const unresolved = new Set(t.window_checks.filter((c) => !c.resolved).map((c) => c.window))
    return t.windows.filter((w) => unresolved.has(w.index)).map((w) => w.start_ms)
  }, [t])

  return (
    <>
      <div className="kt-card">
        <AudioPlayer tickPositions={markedStarts} />
        <SkipControls />
        {t && <Checks transcript={t} />}
      </div>
      <div className="kt-columns">
        <div className="kt-card kt-column" style={{ flexGrow: 2 }}>
          <h3>תמלול</h3>
          {t ? <TranscriptList segments={t.segments} speakers={speakers} /> : <p className="kt-meta">אין תמלול.</p>}
        </div>
        <div className="kt-card kt-column">
          <h3>זיהוי דוברים</h3>
          {view.diarization ? (
            <>
              <div className="kt-checks" style={{ marginBottom: 'var(--kt-space-3)' }}>
                {view.diarization.speakers.map((s) => (
                  <SpeakerChip
                    key={s.speaker}
                    info={speakers.get(s.speaker)}
                    extra={`${s.share < 0.01 ? '<1' : Math.round(s.share * 100)}%`}
                  />
                ))}
              </div>
              <TurnList turns={view.diarization.turns} speakers={speakers} />
            </>
          ) : (
            <p className="kt-meta">אין זיהוי דוברים.</p>
          )}
        </div>
      </div>
    </>
  )
}

function SkipControls() {
  const { jump } = usePlayback()
  return (
    <div style={{ display: 'flex', gap: 'var(--kt-space-2)', flexWrap: 'wrap', alignItems: 'flex-end' }}>
      {[
        [-60_000, 'דקה−'],
        [-10_000, '10 שנ׳−'],
        [10_000, '10 שנ׳+'],
        [60_000, 'דקה+'],
      ].map(([delta, label]) => (
        <button key={label} type="button" className="kt-pill" onClick={() => jump(Number(delta))}>
          {label}
        </button>
      ))}
      <JumpControls />
    </div>
  )
}

function Checks({ transcript }: { transcript: TranscriptRead }) {
  const { seek } = usePlayback()
  const windowStart = new Map(transcript.windows.map((w) => [w.index, w.start_ms]))
  const uncovered = new Set(transcript.windows.filter((w) => w.source === 'uncovered').map((w) => w.index))
  return (
    <div style={{ marginTop: 'var(--kt-space-4)' }}>
      <p className="kt-meta">
        חלונות שסומנו ({transcript.window_checks.length} מתוך {transcript.windows.length}). לחיצה מנגנת מתחילת החלון.
      </p>
      <div className="kt-checks">
        {transcript.window_checks.length === 0 && <span className="kt-meta">אין.</span>}
        {transcript.window_checks.map((c) => (
          <button
            key={`${c.window}-${c.problem}`}
            type="button"
            className="kt-btn kt-btn--secondary"
            onClick={() => seek(windowStart.get(c.window) ?? 0)}
          >
            <span className="kt-time">{formatTime(windowStart.get(c.window) ?? 0)}</span> {PROBLEMS[c.problem] ?? c.problem}
            {uncovered.has(c.window) ? ' (מחוץ לזיהוי)' : ''} ·{' '}
            {c.resolved ? 'תוקן בניסיון חוזר' : c.retried_with ? 'לא תוקן' : 'סומן בלבד'}
          </button>
        ))}
      </div>
      <ClipChecks clips={transcript.clip_checks} />
    </div>
  )
}

// The clips are random samples, not problem spots: only those that failed get a button.
function ClipChecks({ clips }: { clips: TranscriptRead['clip_checks'] }) {
  const { seek } = usePlayback()
  const spacing = { marginTop: 'var(--kt-space-3)' }
  if (clips.length === 0) {
    return (
      <p className="kt-meta" style={spacing}>
        בדיקות קטעים: קטע של 12 שנ׳ תומלל לבד ונמצא בתמלול. היסט = כמה התמלול מקדים (−) או מאחר (+).
      </p>
    )
  }
  const failed = clips.filter((c) => !c.matched)
  const stats = offsetStats(clips.map((c) => c.expected_offset_ms))
  const summary = stats && (
    <>
      היסט ממוצע <Seconds ms={stats.meanMs} /> שנ׳
      {stats.sdMs !== null && (
        <>
          , סטיית תקן <Seconds ms={stats.sdMs} /> שנ׳
        </>
      )}{' '}
      ({stats.count === 1 ? 'קטע אחד' : `${stats.count} קטעים`})
    </>
  )

  if (failed.length === 0) {
    return (
      <p className="kt-meta" style={spacing}>
        {summary ? <>תזמון תקין: {summary}</> : 'לא ניתן היה למדוד את התזמון: בקטעים שנבדקו היו מעט מדי מילים.'}
      </p>
    )
  }
  return (
    <>
      {summary && (
        <p className="kt-meta" style={spacing}>
          בדיקות קטעים: {summary}
        </p>
      )}
      <p className="kt-meta" style={spacing}>
        במקומות הבאים קטע הבדיקה לא נמצא בתמלול, או נמצא בהיסט של יותר מ־3 שנ׳. כדאי להאזין להם.
      </p>
      <div className="kt-checks">
        {failed.map((c) => (
          <button key={c.at_ms} type="button" className="kt-btn kt-btn--secondary" onClick={() => seek(c.at_ms)}>
            <span className="kt-time">{formatTime(c.at_ms)}</span> ·{' '}
            {c.expected_offset_ms !== null ? (
              <>
                היסט <Seconds ms={c.expected_offset_ms} /> שנ׳
              </>
            ) : (
              <span className="kt-error">לא נמצא</span>
            )}{' '}
            · {Math.round(c.matched_share * 100)}% מ־{c.clip_words} מילים
          </button>
        ))}
      </div>
    </>
  )
}

// kt-time isolates the number as ltr, so its sign stays on its left inside Hebrew text.
function Seconds({ ms }: { ms: number }) {
  // Rounding first avoids "-0.00".
  const seconds = Math.round(ms / 10) / 100 || 0
  return <span className="kt-time">{seconds.toFixed(2).replace('-', '−')}</span>
}

function TranscriptList({ segments, speakers }: { segments: SegmentRead[]; speakers: Map<string, SpeakerInfo> }) {
  return (
    <TimedList
      items={segments}
      emptyLabel="אין קטעי תמלול."
      syncId="transcript"
      rowClassName={(s) => (s.problems.length > 0 ? 'kt-row--marked' : undefined)}
      renderRow={(segment, index) => {
        const changed = index === 0 || segments[index - 1].speaker !== segment.speaker
        return (
          <>
            <div className="kt-row-time kt-time">{formatTime(segment.start_ms)}</div>
            <div className="kt-row-summary">
              {changed && <SpeakerChip info={segment.speaker ? speakers.get(segment.speaker) : undefined} />}
              {segment.no_speech && (
                <span className="kt-chip kt-chip--other" style={{ marginInlineEnd: 'var(--kt-space-2)' }}>
                  ללא דיבור
                </span>
              )}
              {segment.problems.map((p) => (
                <span key={p} className="kt-chip kt-chip--other" style={{ marginInlineEnd: 'var(--kt-space-2)' }}>
                  {PROBLEMS[p] ?? p}
                </span>
              ))}
              {segment.text}
              {segment.from_retry && <span className="kt-note">(ניסיון חוזר)</span>}
            </div>
          </>
        )
      }}
    />
  )
}

function TurnList({ turns, speakers }: { turns: DiarizationTurn[]; speakers: Map<string, SpeakerInfo> }) {
  return (
    <TimedList
      items={turns}
      emptyLabel="אין תורות."
      syncId="turns"
      renderRow={(turn) => (
        <>
          <div className="kt-row-time kt-time">{formatTime(turn.start_ms)}</div>
          <div className="kt-row-summary">
            <SpeakerChip info={speakers.get(turn.speaker)} />
            <span className="kt-time">{((turn.end_ms - turn.start_ms) / 1000).toFixed(1)} שנ׳</span>
          </div>
        </>
      )}
    />
  )
}
