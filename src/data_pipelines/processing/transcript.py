"""What a speech recognition model said about a lesson (`transcriptions.result`), and
reading it as text with times. No model code here, so readers can load it without
transformers."""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from data_pipelines.processing.text import words
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.windows import Window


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
    # A short clip that checks the transcription's timing.
    CLIP = "clip"


class Section(BaseModel):
    """A stretch of a lesson given to a model."""

    kind: SectionKind
    start_ms: int
    end_ms: int


class RawSection(Section):
    segments: list[RawSegment]


class RawTranscription(BaseModel):
    """One model run over one lesson, kept as it came: nothing chosen, dropped or judged."""

    config_name: str
    config: TranscriptionConfig
    windows: list[Window]
    # One for each window, and the clips.
    sections: list[RawSection]
    decoded_duration_ms: int
    elapsed_s: float
    device: str

    def said_in_windows(self) -> list[tuple[Window, list["TimedText"]]]:
        said = {(s.start_ms, s.end_ms): s.segments for s in self.sections if s.kind == SectionKind.WINDOW}
        return [(w, place_segments(w.start_ms, w.end_ms, said[w.start_ms, w.end_ms])) for w in self.windows]

    def segments(self) -> list["TimedText"]:
        """The whole lesson, in place, without the clips."""
        return [segment for _, placed in self.said_in_windows() for segment in placed]


@dataclass(frozen=True)
class TimedText:
    """Times are absolute, in ms on the 16 kHz decode."""

    start_ms: int
    end_ms: int
    text: str


def place_segments(section_start_ms: int, section_end_ms: int, raw: list[RawSegment]) -> list[TimedText]:
    """Relative segments → absolute ones, missing times filled from their neighbours and
    everything clamped into the section. Empty texts dropped."""
    length = section_end_ms - section_start_ms
    placed = []
    previous_end = 0
    for i, segment in enumerate(raw):
        if not segment.text.strip():
            continue
        start = segment.start_ms if segment.start_ms is not None else previous_end
        end = segment.end_ms
        if end is None:
            next_start = next((s.start_ms for s in raw[i + 1 :] if s.start_ms is not None), None)
            end = next_start if next_start is not None else length
        start = min(max(start, 0), length)
        end = min(max(end, start), length)
        placed.append(TimedText(section_start_ms + start, section_start_ms + end, segment.text.strip()))
        previous_end = end
    return placed


def timed_words(segments: list[TimedText]) -> list[tuple[str, int]]:
    """Each normalised word with a time interpolated inside its segment."""
    timed = []
    for segment in segments:
        ws = words(segment.text)
        for i, w in enumerate(ws):
            timed.append((w, segment.start_ms + round((segment.end_ms - segment.start_ms) * (i + 0.5) / len(ws))))
    return timed
