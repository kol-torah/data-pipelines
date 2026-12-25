import { describe, expect, it } from 'vitest'
import type { Division, Item, LessonMarks, Line } from '../api/splitting'
import { firstLine, markFor, newestRuns, roleOf, stretches, toggleMissing, withMark } from './divisions'

const item = (over: Partial<Item>): Item => ({
  kind: 'question',
  title: '',
  began_before: false,
  goes_on_after: false,
  lines: [],
  question: [],
  circumstances: [],
  answer: [],
  origin: null,
  answer_state: null,
  ...over,
})
const lines: Line[] = Array.from({ length: 10 }, (_, i) => ({
  number: i + 1,
  start_ms: i * 1000,
  end_ms: i * 1000 + 900,
  speaker: null,
  text: '',
  other: null,
  from_second: false,
}))
const asked = item({ question: [{ first: 2, last: 3 }], answer: [{ first: 3, last: 5 }, { first: 8, last: 9 }] })
const empty: LessonMarks = { items: [], missing: [] }

describe('divisions', () => {
  it('knows what a line is in an item', () => {
    expect([1, 2, 3, 4, 7, 9].map((n) => roleOf(asked, n))).toEqual([null, 'question', 'question', 'answer', null, 'answer'])
    expect(firstLine(asked)).toBe(2)
  })

  it('leaves only the newest run of each model', () => {
    const run = (key: string, name: string) => ({ key, name }) as Division
    const all = [run('reference', 'reference'), run('g2', 'gemma'), run('q2', 'qwen'), run('g1', 'gemma'), run('q1', 'qwen')]
    expect(newestRuns(all).map((d) => d.key)).toEqual(['reference', 'g2', 'q2'])
  })

  it('joins neighbouring lines into stretches', () => {
    expect(stretches(asked, lines)).toEqual([
      { startMs: 1000, endMs: 4900 },
      { startMs: 7000, endMs: 8900 },
    ])
  })

  it('finds a mark on the same item from another model, and not on another item', () => {
    const marks = withMark(empty, asked, 't', 'right', '')
    expect(markFor(marks, { ...asked, title: 'אחר' }, 't')?.verdict).toBe('right')
    expect(markFor(marks, asked, 'another text')).toBeUndefined()
    expect(markFor(marks, item({ question: [{ first: 2, last: 3 }] }), 't')).toBeUndefined()
  })

  it('replaces and removes a mark', () => {
    const changed = withMark(withMark(empty, asked, 't', 'right', ''), asked, 't', 'joined', 'שתיים')
    expect(changed.items.map((m) => [m.verdict, m.note])).toEqual([['joined', 'שתיים']])
    expect(withMark(changed, asked, 't', null, '')).toEqual(empty)
  })

  it('marks a missing question and takes it off', () => {
    const marks = toggleMissing(empty, 't', 4)
    expect(marks.missing).toEqual([{ text_id: 't', line: 4, note: '' }])
    expect(toggleMissing(marks, 't', 4)).toEqual(empty)
  })
})
