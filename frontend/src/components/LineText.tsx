import type { ReactNode } from 'react'
import type { Line } from '../api/splitting'
import { formatTime } from '../lib/formatTime'

/** One line of a lesson's combined text: who, what the main transcription heard, and the
 *  other one's wording where it differs. `above`: something to show before the text. */
export function LineText({ line, above }: { line: Line; above?: ReactNode }) {
  return (
    <>
      <div className="kt-row-time kt-time">{formatTime(line.start_ms)}</div>
      <div className="kt-row-summary">
        {above}
        {line.speaker && <span className="kt-meta">{line.speaker} </span>}
        {line.text}
        {line.from_second && <span className="kt-meta"> (רק בתמלול השני)</span>}
        {line.other !== null && <div className="kt-other-wording">{line.other || '—'}</div>}
      </div>
    </>
  )
}
