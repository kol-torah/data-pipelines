import type { CheckStatus } from '../api/pipeline'

// transcripts.check_status, on JobStatusBadge's glyphs: passed is done's green disc,
// failed is failed's rubric square, flagged a gold disc (admin.css).
const LABELS: Record<CheckStatus, string> = {
  passed: 'עבר',
  flagged: 'מסומן',
  failed: 'נכשל',
}
const CLASSES: Record<CheckStatus, string> = {
  passed: 'kt-status--done',
  flagged: 'kt-status--flagged',
  failed: 'kt-status--failed',
}

export function CheckStatusBadge({ status }: { status: CheckStatus | null | undefined }) {
  if (!status) return <span className="kt-status">לא תומלל</span>
  return (
    <span className={`kt-status ${CLASSES[status]}`}>
      <span className="kt-status__glyph" />
      {LABELS[status]}
    </span>
  )
}
