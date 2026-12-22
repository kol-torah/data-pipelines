// What a person needs to judge one place where runs disagree: each run's words, the
// agreed words around them, and when to listen.

import { normalize } from './hebrewText'
import type { MultiDiff, RunTokens, TimedText } from './transcriptDiff'

export interface Disagreement {
  /** Index in MultiDiff.groups, which the marks refer to. */
  group: number
  /** Estimated from the position inside the segment: models time segments, not words. */
  startMs: number
  endMs: number
  /** Per run, its own text there; empty when it has nothing. */
  texts: string[]
  /** Agreed words on either side. */
  before: string
  after: string
  /** Words in the longest version: how much is at stake. */
  words: number
}

const CONTEXT_WORDS = 6

export function countWords(text: string): number {
  return normalize(text).split(' ').filter(Boolean).length
}

export function disagreements(runs: TimedText[][], pivot: RunTokens, diff: MultiDiff): Disagreement[] {
  const found = diff.groups.map((group) => ({
    startMs: Infinity,
    endMs: -Infinity,
    pieces: runs.map(() => [] as string[]),
    group,
  }))
  diff.marksPerRun.forEach((marks, run) => {
    for (const mark of marks) {
      const segment = runs[run][mark.segmentIndex]
      const at = (offset: number) =>
        segment.start_ms + (offset / Math.max(1, segment.text.length)) * (segment.end_ms - segment.start_ms)
      const place = found[mark.groupIndex]
      place.pieces[run].push(segment.text.slice(mark.start, mark.end))
      place.startMs = Math.min(place.startMs, at(mark.start))
      place.endMs = Math.max(place.endMs, at(mark.end))
    }
  })

  const pivotText = (from: number, to: number) => {
    const words = []
    for (let i = from; i < to; i++) {
      words.push(runs[0][pivot.segmentOf[i]].text.slice(pivot.startOf[i], pivot.endOf[i]))
    }
    return words.join(' ')
  }
  return found.map(({ startMs, endMs, pieces, group }, i) => {
    const texts = pieces.map((p) => p.join(' '))
    // Up to the neighbouring disagreement: beyond it the words aren't agreed.
    const previousEnd = i > 0 ? diff.groups[i - 1].to + 1 : 0
    const nextStart = i + 1 < diff.groups.length ? diff.groups[i + 1].from : pivot.tokens.length
    return {
      group: i,
      startMs: Math.round(startMs),
      endMs: Math.round(endMs),
      texts,
      before: pivotText(Math.max(previousEnd, group.from - CONTEXT_WORDS), group.from),
      after: pivotText(group.to + 1, Math.min(nextStart, group.to + 1 + CONTEXT_WORDS)),
      words: Math.max(...texts.map(countWords)),
    }
  })
}

/** Whether the versions differ in a word that can change the answer, not only in wording.
 *  `ideas`: normalised word → what it stands for, from the API. */
export function changesMeaning(texts: string[], ideas: Record<string, string>): boolean {
  const said = texts.map((text) =>
    normalize(text)
      .split(' ')
      .map((word) => ideas[word])
      .filter(Boolean)
      .join(' '),
  )
  return new Set(said).size > 1
}

/** The distinct versions, and which runs gave each. Punctuation doesn't make a version. */
export function versions(texts: string[]): { text: string; runs: number[] }[] {
  const byWords = new Map<string, { text: string; runs: number[] }>()
  texts.forEach((text, run) => {
    const key = normalize(text)
    const version = byWords.get(key)
    if (version) version.runs.push(run)
    else byWords.set(key, { text, runs: [run] })
  })
  return [...byWords.values()]
}

interface Span {
  startMs: number
  endMs: number
}

/** Whether a saved passage is this disagreement. Not by exact time: another model in the
 *  comparison moves the edges a little. */
export function samePassage(a: Span, b: Span): boolean {
  const overlap = Math.min(a.endMs, b.endMs) - Math.max(a.startMs, b.startMs)
  const shorter = Math.min(a.endMs - a.startMs, b.endMs - b.startMs)
  return overlap >= 0 && overlap >= shorter / 2
}
