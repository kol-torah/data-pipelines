"""Comparing what the models said for a lesson, and the passages corrected while at it."""

from pydantic import BaseModel, Field


class ComparedLesson(BaseModel):
    lesson_id: int
    title_he: str | None
    series_name_he: str
    configs: list[str]
    references: int


class ComparedSegment(BaseModel):
    start_ms: int
    end_ms: int
    text: str
    speaker: str | None


class ComparedRun(BaseModel):
    transcription_id: int
    config_name: str
    model_id: str
    beam_size: int
    elapsed_s: float
    segments: list[ComparedSegment]


class ReferenceWrite(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    before: str
    after: str
    # Empty: nothing was said there. Null: can't be made out.
    text: str | None


class ReferenceRead(ReferenceWrite):
    id: int


class LessonComparison(BaseModel):
    lesson_id: int
    title_he: str | None
    series_name_he: str
    audio_cached: bool
    # Most speech first.
    speakers: list[str]
    runs: list[ComparedRun]
    references: list[ReferenceRead]


class ConfigScore(BaseModel):
    config_name: str
    # Passages someone corrected in lessons this configuration transcribed.
    passages: int
    exact: int
    words: int
    errors: int
