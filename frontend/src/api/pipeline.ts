import type { components } from './schema'
import { apiFetch } from './client'

// The audio pipeline (routers/pipeline.py), read-only.
export type LessonPipelineView = components['schemas']['LessonPipelineView']
export type RunView = components['schemas']['RunView']
export type RunState = components['schemas']['RunState']
export type FinishedLesson = components['schemas']['FinishedLesson']

export const getLessonView = (lessonId: number) => apiFetch<LessonPipelineView>(`/api/pipeline/lessons/${lessonId}`)
export const getRun = () => apiFetch<RunView>('/api/pipeline/run')
