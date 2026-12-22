import { Link } from 'react-router-dom'
import type { PassProgress, RunView } from '../api/pipeline'
import { formatTime } from '../lib/formatTime'
import { useRun } from '../lib/useRun'

// The latest audio run (pipelines/audio/progress.py): a card for the pilot page, and a
// line in the header while it runs.

const STATUS: Record<NonNullable<RunView['status']>, { label: string; className: string }> = {
  running: { label: 'רצה', className: 'kt-status--running' },
  done: { label: 'הסתיימה', className: 'kt-status--done' },
  aborted: { label: 'נעצרה אחרי כשלונות חוזרים', className: 'kt-status--failed' },
  stopped: { label: 'נעצרה', className: 'kt-status--failed' },
  interrupted: { label: 'נקטעה (התהליך אינו רץ)', className: 'kt-status--failed' },
}

function passName(label: string): string {
  if (label === 'diarize') return 'זיהוי דוברים'
  const config = /^transcribe\[(.+)\]$/.exec(label)?.[1]
  return config ? `תמלול (${config})` : label
}

function minutes(seconds: number): string {
  if (seconds < 60) return 'פחות מדקה'
  const m = Math.round(seconds / 60)
  return m >= 60 ? `${Math.floor(m / 60)} ש׳ ${m % 60} דק׳` : `${m} דק׳`
}

function PassRow({ pass, running }: { pass: PassProgress; running: boolean }) {
  const done = pass.lessons_done + pass.lessons_failed
  const fraction = pass.audio_total_s > 0 ? pass.audio_done_s / pass.audio_total_s : 1
  return (
    <div style={{ marginTop: 'var(--kt-space-3)' }}>
      <p className="kt-meta">
        <strong>{passName(pass.label)}</strong> · {done}/{pass.lessons_total} שיעורים ·{' '}
        <bdi>
          {(pass.audio_done_s / 3600).toFixed(1)}/{(pass.audio_total_s / 3600).toFixed(1)}
        </bdi>{' '}
        שעות שמע
        {pass.lessons_failed > 0 && <span className="kt-error"> · {pass.lessons_failed} נכשלו</span>}
        {running && pass.ended_at == null && pass.remaining_s != null && <> · נותרו כ־{minutes(pass.remaining_s)}</>}
        {pass.ended_at != null && pass.elapsed_s > 0 && (
          <> · {Math.round(pass.audio_done_s / pass.elapsed_s)}× מהזמן האמיתי</>
        )}
      </p>
      <div className="kt-track" style={{ cursor: 'default' }} role="progressbar" aria-valuenow={Math.round(fraction * 100)}>
        <div className="kt-progress" style={{ width: `${fraction * 100}%` }} />
      </div>
    </div>
  )
}

export function RunStatusCard() {
  const { data: run } = useRun()
  if (!run?.state || !run.status) return null
  const { state } = run
  const status = STATUS[run.status]
  const running = run.status === 'running'
  const since = (iso: string) => formatTime(Date.now() - new Date(iso).getTime())
  return (
    <div className="kt-card">
      <h3 style={{ display: 'flex', gap: 'var(--kt-space-3)', alignItems: 'center' }}>
        הריצה האחרונה
        <span className={`kt-status ${status.className}`}>
          <span className="kt-status__glyph" />
          {status.label}
        </span>
      </h3>
      <p className="kt-meta">
        <span className="kt-time">{state.selection}</span> · התחילה {new Date(state.started_at).toLocaleString('he-IL')}
        {state.ended_at && <> · הסתיימה {new Date(state.ended_at).toLocaleString('he-IL')}</>}
        {run.status === 'interrupted' && <> · עדכון אחרון {new Date(state.updated_at).toLocaleString('he-IL')}</>}
      </p>
      {state.error && <p className="kt-error">{state.error}</p>}
      {state.passes.map((pass, i) => (
        <PassRow key={i} pass={pass} running={running} />
      ))}
      {running && state.current && (
        <p className="kt-meta" style={{ marginTop: 'var(--kt-space-3)' }}>
          עכשיו: <Link to={`/pipeline/lessons/${state.current.lesson_id}`}>שיעור {state.current.lesson_id}</Link> (
          {minutes(state.current.duration_s)} שמע), מזה <span className="kt-time">{since(state.current.started_at)}</span>
        </p>
      )}
      {running && !state.current && state.passes.length > 0 && state.passes[state.passes.length - 1].ended_at == null && (
        <p className="kt-meta" style={{ marginTop: 'var(--kt-space-3)' }}>טוען מודל...</p>
      )}
      {state.recent.length > 0 && (
        <details style={{ marginTop: 'var(--kt-space-3)' }}>
          <summary className="kt-meta">אחרונים</summary>
          <div className="kt-table">
            {state.recent.map((r) => (
              <div key={`${r.lesson_id}-${r.elapsed_s}`} className="kt-trow">
                <span className="kt-tcell kt-tcell--narrow">
                  <Link to={`/pipeline/lessons/${r.lesson_id}`} className="kt-time">
                    {r.lesson_id}
                  </Link>
                </span>
                <span className={`kt-tcell kt-tcell--wide${r.ok ? '' : ' kt-error'}`} dir="ltr" style={{ textAlign: 'right' }}>
                  {r.note ?? ''}
                </span>
                <span className="kt-tcell kt-tcell--narrow kt-time">
                  {minutes(r.duration_s)} / {Math.round(r.elapsed_s)} שנ׳
                </span>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  )
}

/** A line in the header while a run is going, from any page. */
export function RunIndicator() {
  const { data: run } = useRun()
  if (run?.status !== 'running' || !run.state) return null
  const pass = run.state.passes[run.state.passes.length - 1]
  return (
    <Link to="/pipeline/manifests/pilot" className="kt-status kt-status--running" style={{ marginInlineEnd: 'var(--kt-space-4)' }}>
      <span className="kt-status__glyph" />
      {pass ? `${passName(pass.label)} ${pass.lessons_done + pass.lessons_failed}/${pass.lessons_total}` : 'מתחילה'}
    </Link>
  )
}
