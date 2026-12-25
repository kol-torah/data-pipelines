import type { Division, Item, ItemMark, LessonMarks, Line, LineRange, Verdict } from '../api/splitting'

export type LineRole = 'question' | 'circumstances' | 'answer' | 'lines'

const ROLES: LineRole[] = ['question', 'circumstances', 'answer', 'lines']

export const rangesOf = (item: Item): LineRange[] => ROLES.flatMap((role) => item[role])

export const firstLine = (item: Item): number => Math.min(...rangesOf(item).map((r) => r.first))

/** What a line is in an item. A line can hold the end of the question and the beginning of
 *  the answer; the question wins, being the shorter. */
export function roleOf(item: Item, line: number): LineRole | null {
  return ROLES.find((role) => item[role].some((r) => r.first <= line && line <= r.last)) ?? null
}

/** The stretches of the lesson an item takes, in order; neighbouring ones as one. Lines are
 *  numbered from 1 without gaps. */
export function stretches(item: Item, lines: Line[]): { startMs: number; endMs: number }[] {
  const joined: LineRange[] = []
  for (const range of rangesOf(item).sort((a, b) => a.first - b.first)) {
    const last = joined[joined.length - 1]
    if (last !== undefined && range.first <= last.last + 1) last.last = Math.max(last.last, range.last)
    else joined.push({ ...range })
  }
  return joined.map((r) => ({ startMs: lines[r.first - 1].start_ms, endMs: lines[r.last - 1].end_ms }))
}

/** Without a model's older runs; the divisions come newest first. */
export const newestRuns = (divisions: Division[]): Division[] =>
  divisions.filter((division, i) => divisions.findIndex((d) => d.name === division.name) === i)

const sameRanges = (a: LineRange[], b: LineRange[]) =>
  a.length === b.length && a.every((r, i) => r.first === b[i].first && r.last === b[i].last)

/** The same item, whichever model gave it: titles don't count. */
export const isMarkOf = (mark: ItemMark, item: Item, textId: string): boolean =>
  mark.text_id === textId && mark.kind === item.kind && ROLES.every((role) => sameRanges(mark[role], item[role]))

export const markFor = (marks: LessonMarks, item: Item, textId: string): ItemMark | undefined =>
  marks.items.find((mark) => isMarkOf(mark, item, textId))

/** Null verdict: takes the mark off. */
export function withMark(
  marks: LessonMarks,
  item: Item,
  textId: string,
  verdict: Verdict | null,
  note: string,
): LessonMarks {
  const others = marks.items.filter((mark) => !isMarkOf(mark, item, textId))
  if (verdict === null) return { ...marks, items: others }
  const { kind, lines, question, circumstances, answer } = item
  return {
    ...marks,
    items: [...others, { text_id: textId, kind, lines, question, circumstances, answer, verdict, note }],
  }
}

export function toggleMissing(marks: LessonMarks, textId: string, line: number): LessonMarks {
  const others = marks.missing.filter((m) => m.text_id !== textId || m.line !== line)
  const added = others.length === marks.missing.length ? [{ text_id: textId, line, note: '' }] : []
  return { ...marks, missing: [...others, ...added] }
}
