import type { components } from './schema'
import { apiFetch } from './client'

// Whole-lesson output of several models, and the passages corrected while comparing them
// (routers/comparison.py).
export type ComparedLesson = components['schemas']['ComparedLesson']
export type LessonComparison = components['schemas']['LessonComparison']
export type ReferenceRead = components['schemas']['ReferenceRead']
export type ReferenceWrite = components['schemas']['ReferenceWrite']
export type ConfigScore = components['schemas']['ConfigScore']

const BASE = '/api/pipeline/comparisons'

export const listCompared = () => apiFetch<ComparedLesson[]>(BASE)
export const getComparison = (lessonId: number) => apiFetch<LessonComparison>(`${BASE}/${lessonId}`)
export const getScores = () => apiFetch<ConfigScore[]>(`${BASE}/scores`)

/** Adds a passage, or changes the one with this id. */
export const saveReference = (lessonId: number, body: ReferenceWrite, id?: number) =>
  id === undefined
    ? apiFetch<ReferenceRead>(`${BASE}/${lessonId}/references`, { method: 'POST', body: JSON.stringify(body) })
    : apiFetch<ReferenceRead>(`${BASE}/references/${id}`, { method: 'PUT', body: JSON.stringify(body) })

export const deleteReference = (id: number) => apiFetch<void>(`${BASE}/references/${id}`, { method: 'DELETE' })
