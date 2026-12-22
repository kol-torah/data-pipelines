import { useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import type { LabJob } from '../api/lab'
import type { MergeResult, SpeakerSummary, TranscriptionResult } from '../api/labResults'
import { AudioPlayer } from './AudioPlayer'
import { JumpControls } from './JumpControls'
import { MarkedText } from './MarkedText'
import { PlaybackProvider, usePlayback } from '../contexts/PlaybackContext'
import { TimedList, indexAtTime } from './TimedList'
import { TranscriptSearchBar } from './TranscriptSearchBar'
import { useTranscriptSearch } from '../lib/useTranscriptSearch'
import { isTyping } from '../lib/keyboard'
import { disagreements } from '../lib/disagreements'
import type { Disagreement } from '../lib/disagreements'
import { diffRunsMulti, marksBySegment, tokenizeRun } from '../lib/transcriptDiff'
import type { SegmentMark, TimedText } from '../lib/transcriptDiff'
import { formatTime } from '../lib/formatTime'

export interface RunColumn {
  key: string
  title: string
  /** What this run was: otherwise two columns of Hebrew are indistinguishable. */
  details?: ReactNode
  /** Transcript segments, speaker-tagged when a diarization is selected. */
  segments: (TimedText & { speaker?: string | null })[]
}

// "מנחה" / "שואל N" — the display side of merge.py's SpeakerSummary. Roles come
// from the one selected diarization, so every column agrees by construction.
type ColumnSpeaker = Pick<SpeakerSummary, 'label' | 'role' | 'index'>

function speakerLabel(summary: ColumnSpeaker | undefined): string | undefined {
  if (summary === undefined) return undefined
  return summary.role === 'host' ? 'מנחה' : `שואל ${summary.index}`
}

export function segmentsFor(job: LabJob, preview: MergeResult | undefined): RunColumn['segments'] {
  if (preview !== undefined) return preview.segments
  const result = job.result_json as unknown as TranscriptionResult | null
  return result?.segments ?? []
}

function thinTicks(positionsMs: number[], max: number): number[] {
  if (positionsMs.length <= max) return positionsMs
  const step = Math.ceil(positionsMs.length / max)
  return positionsMs.filter((_, i) => i % step === 0)
}

export function RunComparison({
  lessonId,
  columns,
  speakers,
  joinWithin = 0,
  isSerious,
  isDone,
  renderPlace,
}: {
  lessonId: number
  columns: RunColumn[]
  speakers: ColumnSpeaker[]
  /** See diffRunsMulti. */
  joinWithin?: number
  /** Whether a disagreement matters whatever its length; these can be shown alone. */
  isSerious?: (place: Disagreement) => boolean
  /** Whether a disagreement needs no more attention. */
  isDone?: (place: Disagreement) => boolean
  /** Something to do about the current disagreement; `goOn` moves to the next one that
   *  isn't done. */
  renderPlace?: (place: Disagreement, goOn: () => void) => ReactNode
}) {
  // Search and the tick track read the first column; disagreement marking reads
  // all of them equally (see diffRunsMulti — no run is a reference).
  const first = columns[0]

  const speakerByLabel = useMemo(
    () => new Map(speakers.map((speaker) => [speaker.label, speaker])),
    [speakers],
  )

  // One multi-way comparison, not N pairwise ones: a word is marked in *every*
  // run wherever the runs disagree, including the runs that agree with each
  // other. ~12k tokens per run for a 95-minute lesson; fast when the runs mostly
  // agree, which they do.
  const { diff, places } = useMemo(() => {
    if (columns.length < 2) return { diff: null, places: [] }
    const tokens = columns.map((column) => tokenizeRun(column.segments))
    const compared = diffRunsMulti(tokens, joinWithin)
    return { diff: compared, places: disagreements(columns.map((c) => c.segments), tokens[0], compared) }
  }, [columns, joinWithin])

  const marksByColumn = useMemo(
    () => columns.map((_, index) => marksBySegment(diff?.marksPerRun[index] ?? [])),
    [columns, diff],
  )

  // The moment under the pointer, shared across columns: hovering a row marks
  // the same stretch of lesson in the others. Segment boundaries differ between
  // runs, so one hovered row can light up two rows elsewhere — which is itself
  // worth seeing, since it shows how the runs chunked the same speech.
  const [hoveredSpan, setHoveredSpan] = useState<{ start_ms: number; end_ms: number } | null>(null)

  // An object, so that going to the same place again is a change.
  const [visit, setVisit] = useState<{ group: number } | null>(null)
  useEffect(() => setVisit(null), [places.length])
  const currentGroup = visit?.group ?? null

  // Each column goes to its own marked words; one that has none there, to the time.
  const jumps = useMemo(() => {
    const place = visit === null ? undefined : places[visit.group]
    if (place === undefined) return undefined
    return columns.map((column, i) => {
      const mark = diff?.marksPerRun[i].find((m) => m.groupIndex === place.group)
      return { index: mark?.segmentIndex ?? indexAtTime(column.segments, place.startMs) }
    })
  }, [visit, places, columns, diff])

  const search = useTranscriptSearch(useMemo(() => first.segments.map((s) => s.text), [first]))

  const tickPositions = useMemo(
    () => thinTicks(first.segments.map((segment) => segment.start_ms), 80),
    [first],
  )

  return (
    <PlaybackProvider src={`/api/lab/lessons/${lessonId}/audio`}>
      <div className="kt-card">
        <h2>תוצאה מסונכרנת</h2>
        <AudioPlayer tickPositions={tickPositions} />
        <JumpControls />
      </div>

      <div className="kt-card">
        <TranscriptSearchBar search={search} />
        {places.length > 0 && (
          <DifferenceNav
            places={places}
            current={currentGroup}
            onStep={(group) => setVisit({ group })}
            isSerious={isSerious}
            isDone={isDone}
            renderPlace={renderPlace}
          />
        )}
        {diff !== null && (
          <div className="kt-diff-summary">
            {columns.map((column, index) => (
              <span key={column.key} className="kt-meta">
                <bdi>{column.title}</bdi>
                {` — ${((diff.changedPerRun[index] / Math.max(1, diff.tokensPerRun[index])) * 100).toFixed(1)}% מילים במחלוקת`}
                {` · ${column.segments.length} קטעים`}
              </span>
            ))}
          </div>
        )}
      </div>

      <div className="kt-columns">
        {columns.map((column, index) => (
          <TranscriptColumn
            key={column.key}
            column={column}
            marks={marksByColumn[index]}
            currentGroup={currentGroup ?? undefined}
            jump={jumps?.[index]}
            search={index === 0 ? search : undefined}
            speakerByLabel={speakerByLabel}
            hoveredSpan={hoveredSpan}
            onHoverSpan={setHoveredSpan}
          />
        ))}
      </div>
    </PlaybackProvider>
  )
}

const SIZES = [1, 2, 3, 5, 10]
// Listening starts a little before a place and stops a little after it: its times are
// estimates.
const LEAD_MS = 2_000
const TAIL_MS = 1_500

/** Moves between the places the runs disagree, by button, list or key. Going to one
 *  moves every column to its words there, and plays just that passage. */
function DifferenceNav({
  places,
  current,
  onStep,
  isSerious,
  isDone,
  renderPlace,
}: {
  places: Disagreement[]
  current: number | null
  onStep: (group: number) => void
  isSerious?: (place: Disagreement) => boolean
  isDone?: (place: Disagreement) => boolean
  renderPlace?: (place: Disagreement, goOn: () => void) => ReactNode
}) {
  const { currentMs, isPlaying, play, pause, seek } = usePlayback()
  // Everything, until asked for less: a difference left out looks like one not found.
  const [minWords, setMinWords] = useState(1)
  const [autoPlay, setAutoPlay] = useState(true)
  const stopAt = useRef<number | null>(null)
  const [seriousOnly, setSeriousOnly] = useState(false)
  const serious = isSerious ? places.filter(isSerious) : []
  const shown = seriousOnly ? serious : places.filter((place) => place.words >= minWords)
  const place = current === null ? undefined : places[current]
  const position = shown.findIndex((p) => p.group === current)

  useEffect(() => {
    if (stopAt.current !== null && isPlaying && currentMs >= stopAt.current) {
      stopAt.current = null
      pause()
    }
  }, [currentMs, isPlaying, pause])

  const listen = (to: Disagreement) => {
    stopAt.current = to.endMs + TAIL_MS
    seek(to.startMs - LEAD_MS)
    play()
  }
  const goTo = (to: Disagreement | undefined) => {
    if (to === undefined) return
    onStep(to.group)
    if (autoPlay) listen(to)
    else seek(to.startMs - LEAD_MS)
  }
  const step = (delta: 1 | -1) => {
    if (delta === 1) goTo(shown.find((p) => p.group > (current ?? -1)) ?? shown[0])
    else goTo([...shown].reverse().find((p) => p.group < (current ?? Infinity)) ?? shown[shown.length - 1])
  }
  const goOn = () => {
    const left = shown.filter((p) => p.group !== current && !isDone?.(p))
    goTo(left.find((p) => p.group > (current ?? -1)) ?? left[0])
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (isTyping(event) || event.ctrlKey || event.metaKey || event.altKey) return
      // By code: the same keys whether the keyboard is in Hebrew or in English.
      if (event.code === 'KeyN') step(1)
      else if (event.code === 'KeyP') step(-1)
      else if (event.code === 'KeyR' && place) listen(place)
      else if (event.code === 'Space' && !(event.target as HTMLElement).closest('button, a')) {
        event.preventDefault()
        stopAt.current = null
        if (isPlaying) pause()
        else play()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  // Buttons clicked with the mouse don't take the focus, or Space would press them again.
  const keepFocus = (event: React.MouseEvent) => event.preventDefault()
  const done = isDone ? shown.filter(isDone).length : 0
  return (
    <div>
      <div className="kt-search" style={{ flexWrap: 'wrap' }}>
        <label className="kt-meta">
          הבדלים של{' '}
          <select value={minWords} disabled={seriousOnly} onChange={(event) => setMinWords(Number(event.target.value))}>
            {SIZES.map((size) => (
              <option key={size} value={size}>
                {size === 1 ? 'מילה ומעלה' : `${size} מילים ומעלה`} ({places.filter((p) => p.words >= size).length})
              </option>
            ))}
          </select>
        </label>
        {isSerious && (
          <label className="kt-meta">
            <input type="checkbox" checked={seriousOnly} onChange={(event) => setSeriousOnly(event.target.checked)} />{' '}
            רק הבדלים במילים שמשנות פסק, המודגשים ברשימה ({serious.length})
          </label>
        )}
        <span className="kt-meta kt-search-count">
          <span className="kt-time">
            {position + 1 || '–'} / {shown.length}
          </span>
          {isDone && ` · נבדקו ${done}`}
        </span>
        <button
          type="button"
          className="kt-btn kt-btn--secondary"
          aria-label="ההבדל הקודם"
          title="P"
          disabled={shown.length === 0}
          onMouseDown={keepFocus}
          onClick={() => step(-1)}
        >
          ▲
        </button>
        <button
          type="button"
          className="kt-btn kt-btn--secondary"
          aria-label="ההבדל הבא"
          title="N"
          disabled={shown.length === 0}
          onMouseDown={keepFocus}
          onClick={() => step(1)}
        >
          ▼
        </button>
        <label className="kt-meta">
          <input type="checkbox" checked={autoPlay} onChange={(event) => setAutoPlay(event.target.checked)} /> ניגון
          אוטומטי
        </label>
        <span className="kt-meta">
          מקשים: <kbd>N</kbd> הבא · <kbd>P</kbd> הקודם · <kbd>R</kbd> שוב · <bdi>רווח</bdi> ניגון/עצירה
          {renderPlace && (
            <>
              {' '}
              · <kbd>1</kbd>–<kbd>9</kbd> בחירת נוסח
            </>
          )}
        </span>
      </div>
      <div className="kt-places">
        {shown.map((p) => (
          <button
            key={p.group}
            type="button"
            className={`kt-pill${isSerious?.(p) ? ' is-serious' : ''}${p.group === current ? ' is-current' : ''}`}
            onMouseDown={keepFocus}
            onClick={() => goTo(p)}
          >
            {isDone?.(p) && '✓ '}
            <span className="kt-time">{formatTime(p.startMs)}</span> · <bdi>{p.words}</bdi>
          </button>
        ))}
      </div>
      {place && renderPlace?.(place, goOn)}
    </div>
  )
}

function TranscriptColumn({
  column,
  marks,
  currentGroup,
  jump,
  search,
  speakerByLabel,
  hoveredSpan,
  onHoverSpan,
}: {
  column: RunColumn
  marks: Map<number, SegmentMark[]>
  currentGroup: number | undefined
  jump: { index: number } | undefined
  search: ReturnType<typeof useTranscriptSearch> | undefined
  speakerByLabel: Map<string, ColumnSpeaker>
  hoveredSpan: { start_ms: number; end_ms: number } | null
  onHoverSpan: (span: { start_ms: number; end_ms: number } | null) => void
}) {
  return (
    <div className="kt-card kt-column">
      <h3>
        <bdi>{column.title}</bdi>
      </h3>
      {column.details && <p className="kt-meta kt-column-params">{column.details}</p>}
      <TimedList
        items={column.segments}
        emptyLabel="אין קטעי תמלול."
        syncId={`run-${column.key}`}
        focusIndex={search?.focusIndex}
        jump={jump}
        onHoverItem={(item) =>
          onHoverSpan(item === null ? null : { start_ms: item.start_ms, end_ms: item.end_ms })
        }
        rowClassName={(segment) =>
          hoveredSpan !== null &&
          segment.start_ms < hoveredSpan.end_ms &&
          segment.end_ms > hoveredSpan.start_ms
            ? 'kt-row--peer'
            : undefined
        }
        renderRow={(segment, index) => {
          const summary = segment.speaker ? speakerByLabel.get(segment.speaker) : undefined
          const previous = column.segments[index - 1]
          const changed = index === 0 || previous?.speaker !== segment.speaker
          const textMarks = [
            ...(marks.get(index) ?? []).map((mark) => ({
              start: mark.start,
              end: mark.end,
              className: `kt-diff${mark.groupIndex === currentGroup ? ' kt-diff--current' : ''}`,
            })),
            ...(search?.hits.get(index) ?? []).map((hit) => ({
              start: hit.start,
              end: hit.end,
              className: `kt-hit${hit.matchIndex === search?.currentMatch ? ' kt-hit--current' : ''}`,
            })),
          ]
          return (
            <>
              <div className="kt-row-time kt-time">{formatTime(segment.start_ms)}</div>
              <div className="kt-row-summary">
                {changed && summary && (
                  // The chip carries speaker identity — the row's inline-start edge
                  // is reserved for playback, and a row can be both at once
                  // (run-comparison-plan.md §4.4).
                  <span
                    className={`kt-chip kt-chip--speaker kt-chip--${summary.role}`}
                    title={segment.speaker ?? undefined}
                  >
                    {speakerLabel(summary)}
                  </span>
                )}
                <MarkedText text={segment.text} marks={textMarks} />
              </div>
            </>
          )
        }}
      />
    </div>
  )
}
