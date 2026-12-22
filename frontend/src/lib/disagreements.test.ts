import { describe, expect, it } from 'vitest'
import { changesMeaning, disagreements, samePassage, versions } from './disagreements'
import { diffRunsMulti, tokenizeRun } from './transcriptDiff'
import type { TimedText } from './transcriptDiff'

const seg = (start_ms: number, end_ms: number, text: string): TimedText => ({ start_ms, end_ms, text })

function compare(runs: TimedText[][], joinWithin = 2) {
  const tokens = runs.map(tokenizeRun)
  return disagreements(runs, tokens[0], diffRunsMulti(tokens, joinWithin))
}

describe('disagreements', () => {
  it('gives each version, the agreed words around it, and an estimated time', () => {
    const a = [seg(0, 10_000, 'הרב אמר היום, אסור לאכול חמץ בפסח')]
    const b = [seg(0, 10_000, 'הרב אמר היום מותר לאכול חמץ בפסח')]
    const [d] = compare([a, b])
    expect(d.texts).toEqual(['אסור', 'מותר'])
    expect([d.before, d.after]).toEqual(['הרב אמר היום', 'לאכול חמץ בפסח'])
    expect(d.startMs).toBeGreaterThan(3_000)
    expect(d.endMs).toBeLessThan(7_000)
    expect(d.words).toBe(1)
  })

  it('joins disagreements separated by a couple of agreed words into one phrase', () => {
    const a = [seg(0, 10_000, 'א ב ג ד ה ו ז ח ט י')]
    const b = [seg(0, 10_000, 'א ב X ד Y ו ז ח ט Z')]
    const found = compare([a, b])
    expect(found.map((d) => d.texts)).toEqual([['ג ד ה', 'X ד Y'], ['י', 'Z']])
    // Context stops at the neighbouring disagreement.
    expect([found[0].after, found[1].before]).toEqual(['ו ז ח ט', 'ו ז ח ט'])
    expect(compare([a, b], 0)).toHaveLength(3)
  })

  it('sizes a place by the longest version, so skipped speech stands out', () => {
    const a = [seg(0, 10_000, 'הרב אמר ככה וכולם שמעו')]
    const b = [seg(0, 10_000, 'הרב אמר ככה ואז השואל שאל עוד שאלה אחת ארוכה וכולם שמעו')]
    expect(compare([a, b])[0].words).toBeGreaterThanOrEqual(7)
  })
})

it('changesMeaning: a different ruling, not different wording around the same one', () => {
  const ideas = { לא: 'לא', שלא: 'לא', אסור: 'אסור', מותר: 'מותר' }
  expect(changesMeaning(['הוא יוצא', 'הוא לא יוצא'], ideas)).toBe(true)
  expect(changesMeaning(['אסור', 'אסור', 'מותר'], ideas)).toBe(true)
  expect(changesMeaning(['אמר שלא, יוצא', 'לא יצא'], ideas)).toBe(false)
})

it('versions: identical words are one version, whatever the punctuation', () => {
  expect(versions(['אסור,', 'מותר', 'אסור'])).toEqual([
    { text: 'אסור,', runs: [0, 2] },
    { text: 'מותר', runs: [1] },
  ])
})

it('samePassage: a little off is the same, the next passage is not', () => {
  const saved = { startMs: 10_000, endMs: 12_000 }
  expect(samePassage(saved, { startMs: 10_400, endMs: 12_600 })).toBe(true)
  expect(samePassage(saved, { startMs: 11_900, endMs: 14_000 })).toBe(false)
  expect(samePassage(saved, { startMs: 13_000, endMs: 14_000 })).toBe(false)
})
