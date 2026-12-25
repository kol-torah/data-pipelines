import { usePlayback } from '../contexts/PlaybackContext'
import type { Division, Item, Line } from '../api/splitting'
import { itemNotes } from '../lib/divisionLabels'
import { stretches } from '../lib/divisions'
import { formatTime } from '../lib/formatTime'

/** Every division of the lesson along the same time line, one above the other, so that
 *  where they differ is seen without reading. */
export function DivisionStrips({
  divisions,
  lines,
  chosen,
  selected,
  onPick,
  nameOf,
}: {
  divisions: Division[]
  lines: Line[]
  chosen: Division
  selected: Item | null
  onPick: (division: Division, item: Item | null) => void
  nameOf: (division: Division) => string
}) {
  const { currentMs, durationMs } = usePlayback()
  const total = durationMs || lines[lines.length - 1].end_ms
  const at = (ms: number) => `${(ms / total) * 100}%`
  return (
    <div className="kt-strips">
      {divisions.map((division) => (
        <div key={division.key} className={`kt-strip-row${division === chosen ? ' is-chosen' : ''}`}>
          <button type="button" className="kt-strip-name" onClick={() => onPick(division, null)}>
            <bdi>{nameOf(division)}</bdi>
          </button>
          <div className="kt-strip">
            {division.items.flatMap((item, i) =>
              stretches(item, lines).map(({ startMs, endMs }) => (
                <button
                  key={`${i}-${startMs}`}
                  type="button"
                  className={[
                    'kt-block',
                    `kt-block--${item.kind}`,
                    item.origin === 'rabbi' && 'is-raised',
                    item === selected && 'is-selected',
                  ]
                    .filter(Boolean)
                    .join(' ')}
                  style={{ insetInlineStart: at(startMs), width: at(endMs - startMs) }}
                  title={[formatTime(startMs), item.title, ...itemNotes(item)].join(' · ')}
                  aria-label={`${formatTime(startMs)} ${item.title}`}
                  onClick={() => onPick(division, item)}
                />
              )),
            )}
            <div className="kt-strip-now" style={{ insetInlineStart: at(currentMs) }} />
          </div>
        </div>
      ))}
    </div>
  )
}
