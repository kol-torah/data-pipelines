"""The stored shapes of transcription (m1-transcripts-plan.md §5.4, §5.6): what the
models said (`transcriptions.result`), and the transcript post-processing makes of it
(`transcripts.result`). No model code here, so readers (the lab, state queries) can load
it without transformers."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.windows import Window

# "gap": diarized speech that got no text (transcript_checks.speech_gaps).
Problem = Literal["timestamps", "repetition", "empty", "word_rate", "gap"]


class CheckStatus(StrEnum):
    """`transcripts.check_status`."""

    PASSED = "passed"
    # Usable, with some windows marked.
    FLAGGED = "flagged"
    # Not usable.
    FAILED = "failed"


@dataclass(frozen=True)
class RawSegment:
    """A segment as Whisper gave it: times relative to the audio it was given, either may
    be missing."""

    start_ms: int | None
    end_ms: int | None
    text: str


class SectionKind(StrEnum):
    # A window: the lesson's speech cut to Whisper's input length.
    WINDOW = "window"
    # Diarized speech that got no text, given to the model alone.
    GAP = "gap"
    # A short clip that checks the transcript's timing.
    CLIP = "clip"


class Section(BaseModel):
    """A stretch of a lesson given to a model."""

    kind: SectionKind
    start_ms: int
    end_ms: int

    @property
    def key(self) -> tuple[SectionKind, int, int]:
        return self.kind, self.start_ms, self.end_ms


class RawSection(Section):
    segments: list[RawSegment]


class SectionRequest(Section):
    """Post-processing asks for this stretch to be transcribed again, with more effort."""

    effort: int
    # A window's or a gap's problem; "clip" for a clip that wasn't found.
    reason: Problem | Literal["clip"]


class RawTranscription(BaseModel):
    """One model run over one lesson, kept as it came: nothing chosen, dropped or
    judged. Effort 1 is the whole lesson; higher efforts are the sections asked for."""

    config_name: str
    config: TranscriptionConfig
    effort: int
    # Of the whole lesson, at effort 1; empty above it.
    windows: list[Window]
    sections: list[RawSection]
    decoded_duration_ms: int
    elapsed_s: float
    device: str


class WindowedSegment(BaseModel):
    # Stable: questions (M2) refer to segments by index.
    index: int
    window: int
    # Absolute, in ms on the 16 kHz decode.
    start_ms: int
    end_ms: int
    text: str
    # From a gap transcribed alone: the window's own transcription had nothing here.
    filled: bool = False
    # Nobody speaks here: diarization heard no one, and the text is a loop ("אההההה"),
    # which is what Whisper makes of a jingle. Kept for the step that labels the parts
    # of a lesson that aren't a question; not a fault in the transcript.
    no_speech: bool = False


class WindowCheck(BaseModel):
    window: int
    problem: Problem
    # Configuration name of the last retry, if one was made.
    retried_with: str | None
    # A retry passed, and its text is the one used.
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
    """The transcript everything after the audio stages reads."""

    config_name: str
    config: TranscriptionConfig
    windows: list[Window]
    segments: list[WindowedSegment]
    window_checks: list[WindowCheck]
    clip_checks: list[ClipCheck]
    decoded_duration_ms: int
    elapsed_s: float
    device: str
