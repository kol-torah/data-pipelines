import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { audioUrl } from '../api/lessonAudio'
import { getLessonView } from '../api/pipeline'
import type { LessonPipelineView } from '../api/pipeline'
import { AudioPlayer } from '../components/AudioPlayer'
import { JumpControls } from '../components/JumpControls'
import { LineText } from '../components/LineText'
import { NotCached } from '../components/NotCached'
import { SourceLink } from '../components/SourceLink'
import { TimedList } from '../components/TimedList'
import { PlaybackProvider, usePlayback } from '../contexts/PlaybackContext'
import { formatTime } from '../lib/formatTime'

// What the audio pipeline stored for one lesson: its text, against its audio.
export function PipelineLessonPage() {
  const id = Number(useParams().lessonId)
  const queryKey = ['pipeline', 'lesson', id]
  const { data: view, error } = useQuery({ queryKey, queryFn: () => getLessonView(id) })

  if (error) return <p className="kt-error">{error.message}</p>
  if (!view) return <p className="kt-meta">טוען...</p>
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <LessonHeader view={view} />
      {!view.audio_cached && <NotCached lessonId={id} queryKey={queryKey} />}
      <PlaybackProvider key={id} src={audioUrl(id)}>
        <Text view={view} />
      </PlaybackProvider>
    </div>
  )
}

function LessonHeader({ view }: { view: LessonPipelineView }) {
  return (
    <div className="kt-card">
      <p className="kt-meta">{view.series_name_he}</p>
      <h2>
        <span className="kt-time">{view.lesson_id}</span> {view.title_he ?? ''}
      </h2>
      <p className="kt-meta">
        {view.date && <>{new Date(view.date).toLocaleDateString('he-IL')} · </>}
        <SourceLink url={view.url} />
      </p>
      {view.holds
        .filter((hold) => hold.resolved_at === null)
        .map((hold) => (
          <p key={hold.id} className="kt-error">
            מוחזק ({hold.reason}){hold.note ? `: ${hold.note}` : ''}
          </p>
        ))}
      {!view.diarized && <p className="kt-meta">עדיין לא עבר זיהוי דוברים.</p>}
      {view.speakers.length > 0 && (
        <p className="kt-meta">
          {view.speakers.length} דוברים:{' '}
          <bdi>{view.speakers.map((s) => `${s.speaker} ${Math.max(1, Math.round(s.share * 100))}%`).join(' · ')}</bdi>
        </p>
      )}
      {view.transcriptions.map((t) => (
        <p key={t.config_name} className="kt-meta">
          <bdi>{t.config_name}</bdi> · {Math.round(t.words_per_minute)} מילים לדקה ·{' '}
          {new Date(t.created_at).toLocaleString('he-IL')}
          {t.problems.map((problem) => (
            <bdi key={problem} className="kt-error">
              {' '}
              {problem}
            </bdi>
          ))}
        </p>
      ))}
    </div>
  )
}

function Text({ view }: { view: LessonPipelineView }) {
  const { seek, play } = usePlayback()
  return (
    <>
      <div className="kt-card">
        <AudioPlayer tickPositions={view.missed.map((stretch) => stretch.start_ms)} />
        <JumpControls />
        {view.missed.length > 0 && (
          <div className="kt-notices">
            <p>
              דיבור שאין לו תמלול:{' '}
              {view.missed.map(({ start_ms, end_ms }) => (
                <button
                  key={start_ms}
                  type="button"
                  className="kt-pill"
                  onClick={() => {
                    seek(start_ms)
                    play()
                  }}
                >
                  <span className="kt-time">{formatTime(start_ms)}</span> {Math.round((end_ms - start_ms) / 1000)} שנ'
                </button>
              ))}
            </p>
          </div>
        )}
      </div>
      <div className="kt-card">
        <h3>התמלול</h3>
        <TimedList items={view.lines} emptyLabel="עדיין לא תומלל." canLetGo renderRow={(line) => <LineText line={line} />} />
      </div>
    </>
  )
}
