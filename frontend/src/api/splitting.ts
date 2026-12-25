import type { components } from './schema'
import { apiFetch } from './client'

// How models divided lessons into questions, and what was decided about it
// (routers/splitting.py).
export type DividedLesson = components['schemas']['DividedLesson']
export type LessonDivisions = components['schemas']['LessonDivisions']
export type Division = components['schemas']['Division']
export type Item = components['schemas']['Item']
export type Line = components['schemas']['Line']
export type LineRange = components['schemas']['LineRange']
export type LessonMarks = components['schemas']['LessonMarks']
export type ItemMark = components['schemas']['ItemMark']
export type Verdict = components['schemas']['Verdict']
export type Kind = components['schemas']['Kind']

const BASE = '/api/splitting'

export const listDivided = () => apiFetch<DividedLesson[]>(BASE)
export const getDivisions = (lessonId: number) => apiFetch<LessonDivisions>(`${BASE}/${lessonId}`)
export const saveMarks = (lessonId: number, marks: LessonMarks) =>
  apiFetch<LessonMarks>(`${BASE}/${lessonId}/marks`, { method: 'PUT', body: JSON.stringify(marks) })
