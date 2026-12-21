"""Comparing the timing of two transcripts of the same audio by their text: where the
same words sit in each. Used to measure a known shift (lesson 13's long-form transcript
against its windowed one) and, later, beside the lab's side-by-side view (§7.4)."""

import statistics
from dataclasses import dataclass
from difflib import SequenceMatcher

from data_pipelines.processing.text import words


@dataclass(frozen=True)
class TimedText:
    start_ms: int
    end_ms: int
    text: str


def timed_words(segments: list[TimedText]) -> list[tuple[str, int]]:
    """Each normalised word with a time interpolated inside its segment."""
    timed = []
    for segment in segments:
        ws = words(segment.text)
        for i, w in enumerate(ws):
            timed.append((w, segment.start_ms + round((segment.end_ms - segment.start_ms) * (i + 0.5) / len(ws))))
    return timed


def word_offsets(reference: list[TimedText], other: list[TimedText]) -> list[tuple[int, int]]:
    """For each word the two transcripts share (by sequence alignment), its time in the
    reference and (other time − reference time)."""
    ref, oth = timed_words(reference), timed_words(other)
    matcher = SequenceMatcher(None, [w for w, _ in ref], [w for w, _ in oth], autojunk=False)
    return [
        (ref[block.a + k][1], oth[block.b + k][1] - ref[block.a + k][1])
        for block in matcher.get_matching_blocks()
        for k in range(block.size)
    ]


def offset_by_period(offsets: list[tuple[int, int]], period_ms: int = 300_000) -> dict[int, int]:
    """Median offset per period of the reference's time, keyed by the period's start."""
    by_period: dict[int, list[int]] = {}
    for at, offset in offsets:
        by_period.setdefault(at // period_ms * period_ms, []).append(offset)
    return {start: round(statistics.median(values)) for start, values in sorted(by_period.items())}
