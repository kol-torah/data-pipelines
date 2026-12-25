import type { Item, Kind, Verdict } from '../api/splitting'

export const KIND_LABELS: Record<Kind, string> = {
  question: 'שאלה',
  teaching: 'דברי הרב',
  announcement: 'הודעות ופרסומות',
  irrelevant: 'לא רלוונטי',
  other: 'אחר',
}

export const VERDICT_LABELS: Record<Verdict, string> = {
  right: 'נכון',
  not_a_question: 'זו לא שאלה',
  joined: 'כמה שאלות יחד',
  part: 'חלק משאלה אחרת',
  wrong_start: 'ההתחלה לא נכונה',
  answer_cut: 'התשובה נקטעה',
  wrong_kind: 'סוג לא נכון',
}

/** What is worth saying about an item beside its title. */
export function itemNotes(item: Item): string[] {
  const notes = []
  if (item.kind !== 'question') notes.push(KIND_LABELS[item.kind])
  if (item.origin === 'read_out') notes.push('הוקראה')
  if (item.origin === 'rabbi') notes.push('הרב העלה בעצמו')
  if (item.answer_state === 'unanswered') notes.push('לא נענתה')
  if (item.answer_state === 'referred') notes.push('הופנה למקום אחר')
  return notes
}
