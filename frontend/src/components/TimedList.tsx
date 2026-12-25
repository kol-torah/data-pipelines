import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useVirtualizer } from '@tanstack/react-virtual'
import { usePlayback } from '../contexts/PlaybackContext'

interface TimedItem {
  start_ms: number
  end_ms: number
}

/** The row that holds `ms` — or, if it falls in a gap between rows, the one
 *  starting after it, so a moment of silence still anchors somewhere sensible. */
function indexAtTime(items: TimedItem[], ms: number): number {
  if (items.length === 0) return -1
  const after = items.findIndex((item) => item.end_ms > ms)
  return after === -1 ? items.length - 1 : after
}

const SCROLL_KEYS = ['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End']

// A list of [start_ms, end_ms) rows synced to the playback position. A two-hour Q&A
// lesson has over a thousand rows, hence @tanstack/react-virtual rather than rendering
// every row.
export function TimedList<T extends TimedItem>({
  items,
  renderRow,
  emptyLabel,
  rowClassName,
  jump,
  canLetGo = false,
}: {
  items: T[]
  renderRow: (item: T, index: number) => ReactNode
  emptyLabel: string
  // Extra class per row.
  rowClassName?: (item: T, index: number) => string | undefined
  // Go to this row now, playing or not. A new object goes there again, even to the same
  // row: the operator may have scrolled away since.
  jump?: { index: number }
  // Scrolling by hand stops the list from following playback, until the operator presses
  // the button that appears or `jump` changes.
  canLetGo?: boolean
}) {
  const { currentMs, seek, isPlaying } = usePlayback()
  const parentRef = useRef<HTMLDivElement>(null)
  const [isFollowing, setIsFollowing] = useState(true)

  const activeIndex = items.findIndex((item) => currentMs >= item.start_ms && currentMs < item.end_ms)

  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 64,
    overscan: 8,
    // Otherwise a scroll started from an effect, as ours are, updates through flushSync,
    // which React rejects. The cost, a frame of unfilled rows, is covered by `overscan`.
    useFlushSync: false,
  })

  const scrollToIndex = (index: number, align: 'auto' | 'center' | 'start') => {
    virtualizer.scrollToIndex(index, { align })
  }

  // Only follow the playhead while audio is actually playing. Following while
  // paused fights the operator: @tanstack/react-virtual re-attempts a
  // scrollToIndex across measurement passes for dynamically-sized rows, so a
  // standing "scroll to the active row" instruction pulls the view back every
  // time a manual scroll re-measures.
  useEffect(() => {
    if (isPlaying && isFollowing && activeIndex >= 0) {
      scrollToIndex(activeIndex, 'auto')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeIndex, isPlaying])

  // After the effect that follows the playhead: a jump usually moves the playhead too,
  // and this is the scroll that should win.
  useEffect(() => {
    if (jump !== undefined && jump.index >= 0) {
      setIsFollowing(true)
      scrollToIndex(jump.index, 'center')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jump])

  // The gestures, not the scroll event: that one also fires for our own scrolling.
  const letGo = canLetGo ? () => setIsFollowing(false) : undefined
  const followAgain = () => {
    setIsFollowing(true)
    scrollToIndex(indexAtTime(items, currentMs), 'center')
  }

  if (items.length === 0) {
    return <p className="kt-meta">{emptyLabel}</p>
  }

  const list = (
    // marginInline/paddingInline cancel out visually (content lands back at its
    // original position) but open up --kt-space-4 of padding on each side —
    // overflow-y:auto here also forces overflow-x to clip (a CSS overflow-spec
    // quirk: "visible" on one axis becomes "auto" when the other isn't
    // "visible"), which would otherwise cut off .kt-row[aria-current]'s own
    // negative-margin "bleed to the card edge" (base.css) right at this
    // container's edge. Clipping happens at the padding edge, not the content
    // edge, so the bleed lands in this new padding buffer instead of getting cut.
    <div
      ref={parentRef}
      onWheel={letGo}
      onTouchMove={letGo}
      // On the list itself and not on a row: the scrollbar.
      onPointerDown={letGo && ((event) => event.target === event.currentTarget && letGo())}
      onKeyDown={letGo && ((event) => SCROLL_KEYS.includes(event.key) && letGo())}
      className="kt-list"
      style={{
        height: 480,
        overflowY: 'auto',
        position: 'relative',
        marginInline: 'calc(-1 * var(--kt-space-4))',
        paddingInline: 'var(--kt-space-4)',
      }}
    >
      {/* flexShrink: 0 is load-bearing, not defensive. The vendored `.kt-list`
          is `display: flex; flex-direction: column` (base.css), which makes this
          spacer a flex item — and flexbox then shrinks its virtual height
          (~82000px on a long lesson) down to the height of the rows that happen
          to be rendered. The scrollbar ends up describing the rendered window
          instead of the whole list, and every scrollToIndex lands short and has
          to converge by inches. */}
      <div
        style={{
          height: virtualizer.getTotalSize(),
          flexShrink: 0,
          position: 'relative',
          width: '100%',
        }}
      >
        {virtualizer.getVirtualItems().map((virtualRow) => {
          const item = items[virtualRow.index]
          const active = virtualRow.index === activeIndex
          return (
            <div
              key={virtualRow.index}
              ref={virtualizer.measureElement}
              data-index={virtualRow.index}
              className={['kt-row', rowClassName?.(item, virtualRow.index)].filter(Boolean).join(' ')}
              aria-current={active ? 'true' : undefined}
              style={{
                position: 'absolute',
                top: 0,
                insetInlineStart: 0,
                insetInlineEnd: 0,
                transform: `translateY(${virtualRow.start}px)`,
              }}
              onClick={() => seek(item.start_ms)}
            >
              {renderRow(item, virtualRow.index)}
            </div>
          )
        })}
      </div>
    </div>
  )
  if (!canLetGo) return list
  return (
    <div className="kt-follow">
      {list}
      {!isFollowing && (
        <button
          type="button"
          className="kt-pill is-current"
          onMouseDown={(event) => event.preventDefault()}
          onClick={followAgain}
        >
          חזרה למעקב אחרי הניגון
        </button>
      )}
    </div>
  )
}
