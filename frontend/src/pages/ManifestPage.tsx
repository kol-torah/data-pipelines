import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { getManifest } from '../api/pipeline'
import type { ManifestRow } from '../api/pipeline'
import { CheckStatusBadge } from '../components/CheckStatusBadge'
import { RunStatusCard } from '../components/RunStatus'
import { useRun } from '../lib/useRun'
import { formatTime } from '../lib/formatTime'

// A manifest's lessons (the pilot, m1-transcripts-plan.md §8.1) and what stages 5 and
// 6 made of each. Refreshes while lessons are still waiting, so a running pass fills
// the table in.
export function ManifestPage() {
  const { name = 'pilot' } = useParams()
  const navigate = useNavigate()
  const { data: run } = useRun()
  const { data: rows, error } = useQuery({
    queryKey: ['pipeline', 'manifest', name],
    queryFn: () => getManifest(name),
    // Lessons fill in while a run is going.
    refetchInterval: run?.status === 'running' ? 15_000 : false,
  })

  if (error) return <p className="kt-error">{error.message}</p>
  if (!rows) return <p className="kt-meta">טוען...</p>

  const bySeries = new Map<string, ManifestRow[]>()
  for (const row of rows) bySeries.set(row.series_name_he, [...(bySeries.get(row.series_name_he) ?? []), row])
  const count = (status: string) => rows.filter((r) => r.transcript_status === status).length
  const waiting = rows.filter((r) => r.transcript_status === null).length

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <div className="kt-card">
        <h2>{name === 'pilot' ? 'הפיילוט' : name}</h2>
        <p className="kt-meta">
          {rows.length} שיעורים · עברו {count('passed')} · מסומנים {count('flagged')} · נכשלו {count('failed')}
          {waiting > 0 && <> · ממתינים {waiting}</>}
        </p>
      </div>
      <RunStatusCard />
      {[...bySeries].map(([series, seriesRows]) => (
        <div className="kt-card" key={series}>
          <h3>{series}</h3>
          <div className="kt-table">
            <div className="kt-trow kt-trow--head">
              <span className="kt-tcell kt-tcell--narrow">שיעור</span>
              <span className="kt-tcell kt-tcell--wide">כותרת · נבחר כי</span>
              <span className="kt-tcell kt-tcell--narrow">אורך</span>
              <span className="kt-tcell kt-tcell--narrow">דוברים</span>
              <span className="kt-tcell">מצב</span>
              <span className="kt-tcell">חלונות מסומנים</span>
              <span className="kt-tcell">היסט מרבי</span>
            </div>
            {seriesRows.map((row) => (
              <div
                key={row.lesson_id}
                className="kt-trow kt-trow--link"
                onClick={() => navigate(`/pipeline/lessons/${row.lesson_id}`)}
              >
                <span className="kt-tcell kt-tcell--narrow">
                  <Link to={`/pipeline/lessons/${row.lesson_id}`} className="kt-time">
                    {row.lesson_id}
                  </Link>
                </span>
                <span className="kt-tcell kt-tcell--wide">
                  <bdi>{row.title_he ?? '—'}</bdi>
                  {/* English, written by propose_pilot.py: its own line, laid out LTR. */}
                  <span className="kt-meta" dir="ltr" style={{ display: 'block', textAlign: 'right' }}>
                    {row.reason}
                  </span>
                </span>
                <span className="kt-tcell kt-tcell--narrow kt-time">
                  {row.duration_ms != null ? formatTime(row.duration_ms) : '—'}
                </span>
                <span className="kt-tcell kt-tcell--narrow">{row.speakers ?? '—'}</span>
                <span className="kt-tcell">
                  {row.open_holds.length > 0 ? (
                    <span className="kt-status">מוחזק: {row.open_holds.join(', ')}</span>
                  ) : row.transcript_status == null && row.speakers != null ? (
                    <span className="kt-status">ממתין לתמלול</span>
                  ) : (
                    <CheckStatusBadge status={row.transcript_status} />
                  )}
                </span>
                <span className="kt-tcell">
                  {row.unresolved_windows == null
                    ? '—'
                    : row.unresolved_windows === 0
                      ? '0'
                      : `${row.unresolved_windows} (${formatTime(row.unresolved_speech_ms ?? 0)} דיבור)`}
                </span>
                <span className="kt-tcell">
                  {row.worst_clip_offset_ms != null && (
                    <span className="kt-time">{(row.worst_clip_offset_ms / 1000).toFixed(1)} שנ'</span>
                  )}
                  {(row.unmatched_clips ?? 0) > 0 && (
                    <span className="kt-error" style={{ display: 'block' }}>
                      <bdi>קטעים שלא נמצאו: {row.unmatched_clips}</bdi>
                    </span>
                  )}
                </span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}
