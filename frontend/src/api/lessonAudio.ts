import { apiFetch } from './client'

export const audioUrl = (lessonId: number) => `/api/lab/lessons/${lessonId}/audio`

/** Fetches the lesson's file from the bucket, if it isn't on this machine. */
export const ensureCached = (lessonId: number) =>
  apiFetch<null>(`/api/lab/lessons/${lessonId}/ensure-cached`, { method: 'POST' })
