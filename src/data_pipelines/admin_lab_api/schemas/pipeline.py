"""Responses of the audio pipeline's review views: what stages 5 and 6 stored for a
lesson, and the pilot's overview (m1-transcripts-plan.md §8)."""

from datetime import datetime

from pydantic import BaseModel

from data_pipelines.db.models import HoldReason
from data_pipelines.processing.transcript import CheckStatus, ClipCheck, Problem, WindowCheck
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window


class HoldRead(BaseModel):
    id: int
    reason: HoldReason
    note: str | None
    created_at: datetime
    resolved_at: datetime | None


class SpeakerShare(BaseModel):
    speaker: str
    speech_ms: int
    # Of all diarized speech.
    share: float
    turns: int


class DiarizationRead(BaseModel):
    id: int
    model_id: str
    is_active: bool
    created_at: datetime
    decoded_duration_ms: int
    elapsed_s: float
    turns: list[DiarizationTurn]
    # Most speech first.
    speakers: list[SpeakerShare]


class TranscriptSummary(BaseModel):
    id: int
    config_name: str
    check_status: CheckStatus
    is_active: bool
    created_at: datetime
    diarization_id: int


class SegmentRead(BaseModel):
    index: int
    window: int
    start_ms: int
    end_ms: int
    text: str
    # The diarization speaker with the most time inside the segment; None if no turn
    # overlaps it (an uncovered window).
    speaker: str | None
    # Problems of the segment's window that the retry didn't resolve.
    problems: list[Problem]
    # The window's text came from the fallback configuration.
    from_fallback: bool


class TranscriptRead(TranscriptSummary):
    # The diarization it was made from is no longer the lesson's active one.
    stale: bool
    windows: list[Window]
    segments: list[SegmentRead]
    window_checks: list[WindowCheck]
    clip_checks: list[ClipCheck]
    decoded_duration_ms: int
    elapsed_s: float
    words_per_minute: float


class LessonPipelineView(BaseModel):
    lesson_id: int
    title_he: str | None
    series_slug: str
    series_name_he: str
    url: str
    date: datetime | None
    # The admin app can play it: the file is in the local cache.
    audio_cached: bool
    holds: list[HoldRead]
    diarization: DiarizationRead | None
    # Newest first.
    transcripts: list[TranscriptSummary]
    # The one asked for, else the active one.
    transcript: TranscriptRead | None


class ManifestRow(BaseModel):
    lesson_id: int
    reason: str
    title_he: str | None
    series_slug: str
    series_name_he: str
    duration_ms: int | None
    speakers: int | None
    transcript_status: CheckStatus | None
    config_name: str | None
    segments: int | None
    # Windows still marked after the retry, and how much speech they hold.
    unresolved_windows: int | None
    unresolved_speech_ms: int | None
    # Largest absolute offset among matched clips.
    worst_clip_offset_ms: int | None
    unmatched_clips: int | None
    open_holds: list[HoldReason]
