"""Scoring a transcription against passages a person corrected. The passage is found by its
time and the words beside it, not by a segment or a model, so a reference made while
comparing some models scores any other."""

from collections.abc import Sequence
from dataclasses import dataclass

from data_pipelines.processing.compare import TimedText
from data_pipelines.processing.text import comparable_words
from data_pipelines.processing.transcript import RawTranscription, SectionKind
from data_pipelines.processing.transcript_checks import place_segments

# How far from the reference's time to look for it. Times are of segments, up to 30 s long
# and up to a few seconds off.
SEARCH_MS = 10_000


@dataclass(frozen=True)
class Passage:
    start_ms: int
    end_ms: int
    before: str
    text: str
    after: str


@dataclass(frozen=True)
class PassageScore:
    words: int
    # Words of the passage that are wrong or missing, and extra words inside it.
    errors: int
    # What the transcription has in the passage's place.
    heard: list[str]


def whole_segments(raw: RawTranscription) -> list[TimedText]:
    """What a model said for the whole lesson, in place, without the clips."""
    said = {s.key: s for s in raw.sections}
    return [
        TimedText(*placed)
        for w in raw.windows
        for placed in place_segments(w, said[SectionKind.WINDOW, w.start_ms, w.end_ms].segments)
    ]


def score_passage(passage: Passage, segments: Sequence[TimedText]) -> PassageScore:
    """Aligns before + text + after to the nearby words with the fewest edits, and counts
    the edits that fall in the text."""
    before, text, after = (comparable_words(t) for t in (passage.before, passage.text, passage.after))
    wanted = [*before, *text, *after]
    lo, hi = passage.start_ms - SEARCH_MS, passage.end_ms + SEARCH_MS
    said = [w for s in segments if s.end_ms >= lo and s.start_ms <= hi for w in comparable_words(s.text)]

    # cost[i][j]: fewest edits that turn wanted[:i] into words of `said` ending at j. It
    # may start anywhere, so row 0 is free.
    cost = [[0] * (len(said) + 1)]
    for i, word in enumerate(wanted, start=1):
        row = [i]
        for j, other in enumerate(said, start=1):
            row.append(min(cost[i - 1][j - 1] + (word != other), cost[i - 1][j] + 1, row[j - 1] + 1))
        cost.append(row)

    errors = 0
    heard: list[str] = []
    first, last = len(before), len(before) + len(text)
    i, j = len(wanted), min(range(len(said) + 1), key=lambda j: cost[-1][j])
    while i > 0:
        if j > 0 and cost[i][j] == cost[i - 1][j - 1] + (wanted[i - 1] != said[j - 1]):
            if first < i <= last:
                errors += wanted[i - 1] != said[j - 1]
                heard.append(said[j - 1])
            i, j = i - 1, j - 1
        elif cost[i][j] == cost[i - 1][j] + 1:
            errors += first < i <= last
            i -= 1
        else:
            if first <= i <= last:
                errors += 1
                heard.append(said[j - 1])
            j -= 1
    return PassageScore(words=len(text), errors=errors, heard=heard[::-1])
