import { Link } from 'react-router-dom'
import type { FinishedLesson, RunState, RunView } from '../api/pipeline'
import { formatTime } from '../lib/formatTime'
import { useRun } from '../lib/useRun'

// The latest diarization and transcription run (pipelines/audio/progress.py): a card for
// the home page, and a line in the header while it runs.

const STATUS: Record<NonNullable<RunView['status']>, { label: string; className: string }> = {
  running: { label: 'רצה', className: 'kt-status--running' },
  done: { label: 'הסתיימה', className: 'kt-status--done' },
  aborted: { label: 'נעצרה אחרי כשלונות חוזרים', className: 'kt-status--failed' },
  stopped: { label: 'נעצרה', className: 'kt-status--failed' },
  interrupted: { label: 'נקטעה (התהליך אינו רץ)', className: 'kt-status--failed' },
}

function duration(seconds: number): string {
  if (seconds < 60) return 'פחות מדקה'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} דק׳`
  const hours = Math.floor(minutes / 60)
  return hours < 24 ? `${hours} ש׳ ${minutes % 60} דק׳` : `${Math.floor(hours / 24)} ימים ${hours % 24} ש׳`
}

function Bar({ done, total }: { done: number; total: number }) {
  const percent = total > 0 ? (100 * done) / total : 0
  return (
    <div className="kt-track" style={{ cursor: 'default' }} role="progressbar" aria-valuenow={Math.round(percent)}>
      <div className="kt-progress" style={{ width: `${percent}%` }} />
    </div>
  )
}

const finished = (state: RunState) => state.lessons_done + state.lessons_failed

export function RunStatusCard() {
  const { data: run } = useRun()
  if (!run) return null
  if (!run.state || !run.status) return <p className="kt-meta">עדיין לא הייתה ריצה של תמלול.</p>
  const { state } = run
  const status = STATUS[run.status]
  const running = run.status === 'running'
  const { current } = state
  return (
    <div className="kt-card">
      <h2 style={{ display: 'flex', gap: 'var(--kt-space-3)', alignItems: 'center' }}>
        ריצת התמלול האחרונה
        <span className={`kt-status ${status.className}`}>
          <span className="kt-status__glyph" />
          {status.label}
        </span>
      </h2>
      <p className="kt-meta">
        <bdi>{state.selection}</bdi> · התחילה {new Date(state.started_at).toLocaleString('he-IL')}
        {state.ended_at && <> · הסתיימה {new Date(state.ended_at).toLocaleString('he-IL')}</>}
        {run.status === 'interrupted' && <> · עדכון אחרון {new Date(state.updated_at).toLocaleString('he-IL')}</>}
      </p>
      {state.error && <p className="kt-error">{state.error}</p>}
      <p className="kt-meta" style={{ marginTop: 'var(--kt-space-3)' }}>
        {finished(state)} מתוך {state.lessons_total} שיעורים ·{' '}
        <bdi>
          {(state.audio_done_s / 3600).toFixed(1)}/{(state.audio_total_s / 3600).toFixed(1)}
        </bdi>{' '}
        שעות שמע
        {state.lessons_failed > 0 && <span className="kt-error"> · {state.lessons_failed} נכשלו</span>}
        {running && state.remaining_s != null && <> · נותרו כ־{duration(state.remaining_s)}</>}
      </p>
      <Bar done={state.audio_done_s} total={state.audio_total_s} />
      {running && current && (
        <>
          <p className="kt-meta" style={{ marginTop: 'var(--kt-space-3)' }}>
            עכשיו: <Link to={`/pipeline/lessons/${current.lesson_id}`}>שיעור {current.lesson_id}</Link> (
            {duration(current.duration_s)} שמע), כבר{' '}
            <span className="kt-time">{formatTime(Date.now() - new Date(current.started_at).getTime())}</span> · שלב{' '}
            {Math.min(current.steps_done + 1, current.steps_total)} מתוך {current.steps_total}
            {current.step && (
              <>
                {' '}
                · <bdi>{current.step}</bdi>
              </>
            )}
          </p>
          {current.step && <Bar done={current.step_done} total={current.step_total} />}
        </>
      )}
      {state.recent.length > 0 && (
        <details style={{ marginTop: 'var(--kt-space-3)' }}>
          <summary className="kt-meta">אחרונים</summary>
          <div className="kt-table">
            {state.recent.map((lesson) => (
              <Finished key={lesson.lesson_id} lesson={lesson} />
            ))}
          </div>
        </details>
      )}
    </div>
  )
}

function Finished({ lesson }: { lesson: FinishedLesson }) {
  return (
    <div className="kt-trow">
      <span className="kt-tcell kt-tcell--narrow">
        <Link to={`/pipeline/lessons/${lesson.lesson_id}`} className="kt-time">
          {lesson.lesson_id}
        </Link>
      </span>
      <span
        className={`kt-tcell kt-tcell--wide${lesson.ok ? '' : ' kt-error'}`}
        dir="ltr"
        style={{ textAlign: 'right' }}
      >
        {lesson.note}
      </span>
      <span className="kt-tcell kt-tcell--narrow">
        {duration(lesson.duration_s)} / {Math.round(lesson.elapsed_s)} שנ׳
      </span>
    </div>
  )
}

/** A line in the header while a run is going, from any page. */
export function RunIndicator() {
  const { data: run } = useRun()
  if (run?.status !== 'running' || !run.state) return null
  return (
    <Link to="/" className="kt-status kt-status--running" style={{ marginInlineEnd: 'var(--kt-space-4)' }}>
      <span className="kt-status__glyph" />
      מתמלל {finished(run.state)}/{run.state.lessons_total}
    </Link>
  )
}
