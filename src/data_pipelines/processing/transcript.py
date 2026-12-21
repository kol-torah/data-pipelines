"""The stored shape of a windowed transcript (m1-transcripts-plan.md §5.4): what goes in
`transcripts.result`. No model code here, so readers (the lab, state queries) can load
it without transformers."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.windows import Window

Problem = Literal["timestamps", "repetition", "empty", "word_rate"]


class CheckStatus(StrEnum):
    """`transcripts.check_status`."""

    PASSED = "passed"
    # Usable, with some windows marked.
    FLAGGED = "flagged"
    # Not usable.
    FAILED = "failed"


class WindowedSegment(BaseModel):
    # Stable: questions (M2) refer to segments by index.
    index: int
    window: int
    # Absolute, in ms on the 16 kHz decode.
    start_ms: int
    end_ms: int
    text: str


class WindowCheck(BaseModel):
    window: int
    problem: Problem
    # Configuration name of the retry, if one was made.
    retried_with: str | None
    # The retry passed, and its text replaced the first attempt's.
    resolved: bool


class ClipCheck(BaseModel):
    """A 12 s clip from the middle of a window, transcribed alone and found in the
    transcript: where its words are in the transcript, against where they are in the
    audio."""

    at_ms: int
    # Median of (transcript time − audio time) over the matched words; None when the
    # clip's words weren't found, or the clip had too few words to tell.
    expected_offset_ms: int | None
    matched: bool
    clip_words: int
    # Share of the clip's words found in the transcript around at_ms.
    matched_share: float


class WindowedTranscript(BaseModel):
    config_name: str
    config: TranscriptionConfig
    windows: list[Window]
    segments: list[WindowedSegment]
    window_checks: list[WindowCheck]
    clip_checks: list[ClipCheck]
    decoded_duration_ms: int
    elapsed_s: float
    device: str
