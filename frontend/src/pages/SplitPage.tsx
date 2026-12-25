import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ensureCached } from '../api/lab'
import { getDivisions, listDivided, saveMarks } from '../api/splitting'
import type { Division, Item, LessonDivisions, LessonMarks, Line, Verdict } from '../api/splitting'
import { AudioPlayer } from '../components/AudioPlayer'
import { DivisionStrips } from '../components/DivisionStrips'
import { TimedList } from '../components/TimedList'
import { PlaybackProvider, usePlayback } from '../contexts/PlaybackContext'
import { VERDICT_LABELS, itemNotes } from '../lib/divisionLabels'
import { firstLine, markFor, newestRuns, roleOf, stretches, toggleMissing, withMark } from '../lib/divisions'
import { formatTime } from '../lib/formatTime'
import { isTyping } from '../lib/keyboard'

// How models divided a lesson into questions, for listening and deciding which are right
// (qa-splitting-test-plan.md §6.1).
export function SplitPage() {
  const { lessonId } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const lessons = useQuery({ queryKey: ['splitting'], queryFn: listDivided })
  const id = lessonId === undefined ? lessons.data?.[0]?.lesson_id : Number(lessonId)
  const view = useQuery({
    queryKey: ['splitting', id],
    queryFn: () => getDivisions(id as number),
    enabled: id !== undefined,
  })
  const cache = useMutation({
    mutationFn: () => ensureCached(id as number),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['splitting', id] }),
  })

  const error = lessons.error ?? view.error ?? cache.error
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--kt-space-5)' }}>
      <div className="kt-card">
        <h2>חלוקה לשאלות</h2>
        {error && <p className="kt-error">{error.message}</p>}
        {lessons.data?.length === 0 && <p className="kt-meta">אף שיעור עוד לא חולק.</p>}
        {lessons.data !== undefined && lessons.data.length > 0 && (
          <div className="kt-field" style={{ maxWidth: '40rem' }}>
            <label htmlFor="lesson-pick">שיעור</label>
            <select id="lesson-pick" value={id} onChange={(e) => navigate(`/pipeline/split/${e.target.value}`)}>
              {lessons.data.map((lesson) => (
                <option key={lesson.lesson_id} value={lesson.lesson_id}>
                  {lesson.lesson_id} · {lesson.series_name_he} · {lesson.title_he ?? '—'} · {lesson.runs} הרצות
                  {lesson.marked > 0 ? ` · סומנו ${lesson.marked}` : ''}
                </option>
              ))}
            </select>
          </div>
        )}
        {view.data && !view.data.audio_cached && (
          <p className="kt-meta">
            הקובץ אינו במטמון המקומי.{' '}
            <button type="button" className="kt-btn" disabled={cache.isPending} onClick={() => cache.mutate()}>
              {cache.isPending ? 'מוריד...' : 'הורד מהדלי'}
            </button>
          </p>
        )}
      </div>
      {view.data && (
        <PlaybackProvider key={view.data.lesson_id} src={`/api/lab/lessons/${view.data.lesson_id}/audio`}>
          <Lesson view={view.data} />
        </PlaybackProvider>
      )}
    </div>
  )
}

// Playback starts a little before an item: its time is a line's.
const LEAD_MS = 1_000

function Lesson({ view }: { view: LessonDivisions }) {
  const { play, pause, isPlaying, seek } = usePlayback()
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: (marks: LessonMarks) => saveMarks(view.lesson_id, marks),
    onSuccess: (marks) => {
      queryClient.setQueryData<LessonDivisions>(['splitting', view.lesson_id], (old) => old && { ...old, marks })
      queryClient.invalidateQueries({ queryKey: ['splitting'], exact: true })
    },
  })
  const [withOlder, setWithOlder] = useState(false)
  const newest = newestRuns(view.divisions)
  const divisions = withOlder ? view.divisions : newest
  const older = view.divisions.length - newest.length
  const [chosenKey, setChosenKey] = useState(divisions[0].key)
  const chosen = divisions.find((d) => d.key === chosenKey) ?? divisions[0]
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null)
  const selected = selectedIndex === null ? null : (chosen.items[selectedIndex] ?? null)
  const [questionsOnly, setQuestionsOnly] = useState(false)
  const [jump, setJump] = useState<{ index: number } | undefined>()

  // Two runs of the same setting need more than its name.
  const nameOf = (division: Division) =>
    division.key === 'reference'
      ? 'Claude'
      : divisions.filter((d) => d.name === division.name).length > 1 && division.created_at
        ? `${division.name} ${new Date(division.created_at).toLocaleTimeString('he-IL', { hour: '2-digit', minute: '2-digit' })}`
        : division.name

  const toggleOlder = () => {
    // The run on the page is about to be hidden.
    if (withOlder && !newest.includes(chosen)) open(newest[0], null)
    setWithOlder(!withOlder)
  }
  const goToLine = (number: number, listen: boolean) => {
    setJump({ index: number - 1 })
    seek(Math.max(0, view.lines[number - 1].start_ms - LEAD_MS))
    if (listen) play()
  }
  const open = (division: Division, item: Item | null) => {
    setChosenKey(division.key)
    setSelectedIndex(item === null ? null : division.items.indexOf(item))
    if (item !== null) goToLine(firstLine(item), true)
  }
  const shown = chosen.items.filter((item) => !questionsOnly || item.kind === 'question')
  const step = (delta: 1 | -1) => {
    const position = selected === null ? -1 : shown.indexOf(selected)
    const next = shown[position === -1 && delta === -1 ? shown.length - 1 : position + delta]
    if (next !== undefined) open(chosen, next)
  }
  const mark = (item: Item, verdict: Verdict | null, note: string) =>
    save.mutate(withMark(view.marks, item, view.text_id, verdict, note))

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (isTyping(event) || event.ctrlKey || event.metaKey || event.altKey) return
      if (event.code === 'KeyN') step(1)
      else if (event.code === 'KeyP') step(-1)
      else if (event.code === 'KeyR' && selected) goToLine(firstLine(selected), true)
      else if (event.code === 'KeyV' && selected) mark(selected, 'right', '')
      else if (event.code === 'Space' && !(event.target as HTMLElement).closest('button, a')) {
        event.preventDefault()
        if (isPlaying) pause()
        else play()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  const startsAt = useMemo(() => {
    const starts = new Map<number, Item[]>()
    for (const item of chosen.items) starts.set(firstLine(item), [...(starts.get(firstLine(item)) ?? []), item])
    return starts
  }, [chosen])
  const missing = new Set(view.marks.missing.filter((m) => m.text_id === view.text_id).map((m) => m.line))
  const questions = chosen.items.filter((item) => item.kind === 'question')
  const judged = chosen.items.filter((item) => markFor(view.marks, item, view.text_id))

  return (
    <>
      <div className="kt-card">
        <p className="kt-meta">
          {view.series_name_he} ·{' '}
          <Link to={`/pipeline/lessons/${view.lesson_id}`}>{view.title_he ?? view.lesson_id}</Link>
          {view.outdated_runs > 0 && ` · ${view.outdated_runs} הרצות על תמלול קודם אינן מוצגות`}
        </p>
        {/* No ticks: the strips below show where everything is. */}
        <AudioPlayer tickPositions={[]} />
        <DivisionStrips
          divisions={divisions}
          lines={view.lines}
          chosen={chosen}
          selected={selected}
          onPick={open}
          nameOf={nameOf}
        />
        {older > 0 && (
          <button type="button" className="kt-pill" aria-pressed={withOlder} onClick={toggleOlder}>
            {withOlder ? 'הסתרת ההרצות הקודמות' : `הצגת הרצות קודמות (${older})`}
          </button>
        )}
        <p className="kt-meta kt-legend">
          <span className="kt-block--question" /> שאלה <span className="kt-block--teaching" /> דברי הרב{' '}
          <span className="kt-block--announcement" /> הודעות ופרסומות <span className="kt-block--irrelevant" /> לא
          רלוונטי <span className="kt-block--other" /> אחר · מקשים: <kbd>N</kbd> הבא · <kbd>P</kbd> הקודם ·{' '}
          <kbd>R</kbd> שוב · <kbd>V</kbd> נכון · <bdi>רווח</bdi> ניגון/עצירה
        </p>
      </div>

      <div className="kt-card">
        <h3>
          <bdi>{nameOf(chosen)}</bdi>
        </h3>
        <p className="kt-meta">
          {questions.length} שאלות · {chosen.items.length - questions.length} קטעים אחרים · סומנו {judged.length} מתוך{' '}
          {chosen.items.length}
          {chosen.elapsed_s !== null && ` · ${Math.round(chosen.elapsed_s / 60)} דק' של המודל`}
          {chosen.cost_usd !== null && chosen.cost_usd > 0 && <bdi>{` · $${chosen.cost_usd.toFixed(3)}`}</bdi>}
        </p>
        {chosen.score && (
          <p className="kt-meta">
            מול Claude: נמצאו {chosen.score.found} מתוך {chosen.score.questions} שאלות · חסרות {chosen.score.missed} ·
            מיותרות {chosen.score.invented} · אוחדו {chosen.score.joined} · פוצלו {chosen.score.split} · התחלה רחוקה{' '}
            {chosen.score.start_off} · תשובה קצרה {chosen.score.answer_cut}
          </p>
        )}
        <Notices division={chosen} lines={view.lines} onGo={(line) => goToLine(line, true)} />
        {save.error && <p className="kt-error">{save.error.message}</p>}
      </div>

      <div className="kt-columns">
        <div className="kt-card kt-column">
          <h3>החלוקה</h3>
          <label className="kt-meta">
            <input type="checkbox" checked={questionsOnly} onChange={(e) => setQuestionsOnly(e.target.checked)} /> רק
            שאלות
          </label>
          <ol className="kt-items">
            {shown.map((item) => (
              <ItemRow
                key={chosen.items.indexOf(item)}
                item={item}
                times={stretches(item, view.lines)}
                isSelected={item === selected}
                mark={markFor(view.marks, item, view.text_id)}
                onOpen={() => open(chosen, item)}
                onMark={(verdict, note) => mark(item, verdict, note)}
              />
            ))}
          </ol>
        </div>
        <div className="kt-card kt-column kt-split-text">
          <h3>התמלול</h3>
          <p className="kt-meta">
            {selected ? (
              <>
                <span className="kt-line--question">השאלה</span> <span className="kt-line--circumstances">נסיבות</span>{' '}
                <span className="kt-line--answer">התשובה</span>
              </>
            ) : (
              'בחרו קטע כדי לראות את השורות שלו.'
            )}
          </p>
          <TimedList
            items={view.lines}
            emptyLabel="אין שורות."
            jump={jump}
            canLetGo
            rowClassName={(line) => {
              const role = selected && roleOf(selected, line.number)
              return role ? `kt-line--${role}` : undefined
            }}
            renderRow={(line) => (
              <TranscriptLine
                line={line}
                starts={startsAt.get(line.number) ?? []}
                isMissing={missing.has(line.number)}
                onToggleMissing={() => save.mutate(toggleMissing(view.marks, view.text_id, line.number))}
              />
            )}
          />
        </div>
      </div>
    </>
  )
}

/** What code noticed, and what Claude wasn't sure about. */
function Notices({ division, lines, onGo }: { division: Division; lines: Line[]; onGo: (line: number) => void }) {
  const place = (line: number, text: string) => (
    <button key={`${line}-${text}`} type="button" className="kt-pill" onClick={() => onGo(line)}>
      <span className="kt-time">{formatTime(lines[line - 1].start_ms)}</span> {text}
    </button>
  )
  const seconds = (first: number, last: number) =>
    `${Math.round((lines[last - 1].end_ms - lines[first - 1].start_ms) / 1000)} שנ'`
  const { failed, checks, doubts } = division
  if (failed.length + checks.uncovered.length + checks.callers_without_question.length + doubts.length === 0) return null
  return (
    <div className="kt-notices">
      {failed.length > 0 && (
        <p className="kt-error">
          המודל לא החזיר תשובה תקינה: {failed.map((r) => place(r.first, seconds(r.first, r.last)))}
        </p>
      )}
      {checks.callers_without_question.length > 0 && (
        <p>הוכרז מאזין ואין שאלה: {checks.callers_without_question.map((line) => place(line, ''))}</p>
      )}
      {checks.uncovered.length > 0 && (
        <p>לא שייך לשום קטע: {checks.uncovered.map((r) => place(r.first, seconds(r.first, r.last)))}</p>
      )}
      {doubts.length > 0 && (
        <details>
          <summary>{doubts.length} מקומות ש־Claude לא היה בטוח בהם</summary>
          {doubts.map((doubt) => (
            <p key={`${doubt.lines.first}-${doubt.why}`}>
              {place(doubt.lines.first, '')} <span dir="auto">{doubt.why}</span>
            </p>
          ))}
        </details>
      )}
    </div>
  )
}

function ItemRow({
  item,
  times,
  isSelected,
  mark,
  onOpen,
  onMark,
}: {
  item: Item
  times: { startMs: number; endMs: number }[]
  isSelected: boolean
  mark: { verdict: Verdict; note: string } | undefined
  onOpen: () => void
  onMark: (verdict: Verdict | null, note: string) => void
}) {
  const [note, setNote] = useState(mark?.note ?? '')
  const row = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (isSelected) row.current?.scrollIntoView({ block: 'nearest' })
  }, [isSelected])
  return (
    <li ref={row} className={`kt-item kt-item--${item.kind}${isSelected ? ' is-selected' : ''}`}>
      <button type="button" className="kt-item-open" onClick={onOpen}>
        <span className="kt-time kt-item-times">
          {times.map(({ startMs, endMs }) => (
            <span key={startMs} dir="ltr">
              {formatTime(startMs)}–{formatTime(endMs)}
            </span>
          ))}
        </span>
        <span>
          {item.title || '—'}
          {itemNotes(item).map((text) => (
            <span key={text} className="kt-chip kt-item-note">
              {text}
            </span>
          ))}
        </span>
      </button>
      <span className="kt-item-mark">
        <button
          type="button"
          className={`kt-pill${mark?.verdict === 'right' ? ' is-current' : ''}`}
          aria-pressed={mark?.verdict === 'right'}
          onClick={() => onMark(mark?.verdict === 'right' ? null : 'right', note)}
        >
          ✓ נכון
        </button>
        <select
          aria-label="מה לא נכון"
          className={mark && mark.verdict !== 'right' ? 'is-wrong' : undefined}
          value={mark && mark.verdict !== 'right' ? mark.verdict : ''}
          onChange={(e) => onMark(e.target.value === '' ? null : (e.target.value as Verdict), note)}
        >
          <option value="">לא נכון...</option>
          {(Object.keys(VERDICT_LABELS) as Verdict[])
            .filter((verdict) => verdict !== 'right')
            .map((verdict) => (
              <option key={verdict} value={verdict}>
                {VERDICT_LABELS[verdict]}
              </option>
            ))}
        </select>
        {mark && (
          <input
            type="text"
            placeholder="הערה"
            value={note}
            onChange={(e) => setNote(e.target.value)}
            onBlur={() => note !== mark.note && onMark(mark.verdict, note)}
          />
        )}
      </span>
    </li>
  )
}

function TranscriptLine({
  line,
  starts,
  isMissing,
  onToggleMissing,
}: {
  line: Line
  starts: Item[]
  isMissing: boolean
  onToggleMissing: () => void
}) {
  return (
    <>
      <div className="kt-row-time kt-time">{formatTime(line.start_ms)}</div>
      <div className="kt-row-summary" style={{ flex: 1 }}>
        {starts.map((item) => (
          <div key={`${item.kind}-${item.title}`} className={`kt-item-start kt-item--${item.kind}`}>
            {item.title || itemNotes(item)[0]}
          </div>
        ))}
        {line.speaker && <span className="kt-meta">{line.speaker} </span>}
        {line.text}
        {line.from_second && <span className="kt-meta"> (רק בתמלול השני)</span>}
        {line.other !== null && <div className="kt-other-wording">{line.other || '—'}</div>}
      </div>
      <button
        type="button"
        className={`kt-pill kt-missing${isMissing ? ' is-current' : ''}`}
        aria-pressed={isMissing}
        onClick={(event) => {
          event.stopPropagation()
          onToggleMissing()
        }}
      >
        {isMissing ? 'חסרה כאן שאלה ✓' : 'חסרה כאן שאלה'}
      </button>
    </>
  )
}
