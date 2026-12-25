"""Responses about the audio pipeline: its latest run, and what it stored for a lesson."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from data_pipelines.db.models import HoldReason
from data_pipelines.pipelines.audio.progress import RunState
from data_pipelines.splitting.text import Line


class HoldRead(BaseModel):
    id: int
    reason: HoldReason
    note: str | None
    created_at: datetime
    resolved_at: datetime | None


class SpeakerShare(BaseModel):
    # As in the lines: "S1" speaks the most.
    speaker: str
    speech_ms: int
    # Of all diarized speech.
    share: float


class TranscriptionRead(BaseModel):
    config_name: str
    created_at: datetime
    words_per_minute: float
    # Why it shouldn't be trusted; usually empty.
    problems: list[str]


class Stretch(BaseModel):
    start_ms: int
    end_ms: int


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
    diarized: bool
    # Most speech first.
    speakers: list[SpeakerShare]
    # The current ones, in the configured order.
    transcriptions: list[TranscriptionRead]
    # The combined text; empty until every transcription is there.
    lines: list[Line]
    # Speech that none of the transcriptions has text for.
    missed: list[Stretch]


class RunView(BaseModel):
    # The latest audio run's own account (pipelines/audio/progress.py); None if there
    # has never been one.
    state: RunState | None
    # Its advisory lock is held: a run is alive.
    lock_held: bool
    # The state's status, except that a run that says it is running but no longer holds
    # the lock was killed: interrupted.
    status: Literal["running", "done", "aborted", "stopped", "interrupted"] | None
