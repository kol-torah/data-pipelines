import type { components } from './schema'
import { apiFetch } from './client'

// The audio pipeline's stored results (routers/pipeline.py), read-only.
export type ManifestRow = components['schemas']['ManifestRow']
export type LessonPipelineView = components['schemas']['LessonPipelineView']
export type TranscriptRead = components['schemas']['TranscriptRead']
export type SegmentRead = components['schemas']['SegmentRead']
export type DiarizationRead = components['schemas']['DiarizationRead']
export type DiarizationTurn = components['schemas']['DiarizationTurn']
export type CheckStatus = components['schemas']['CheckStatus']

export const getManifest = (name: string) => apiFetch<ManifestRow[]>(`/api/pipeline/manifests/${name}`)

export const getLessonView = (lessonId: number, transcriptId?: number) =>
  apiFetch<LessonPipelineView>(
    `/api/pipeline/lessons/${lessonId}${transcriptId !== undefined ? `?transcript=${transcriptId}` : ''}`,
  )

export type RunView = components['schemas']['RunView']
export type PassProgress = components['schemas']['PassProgress']

export const getRun = () => apiFetch<RunView>('/api/pipeline/run')
