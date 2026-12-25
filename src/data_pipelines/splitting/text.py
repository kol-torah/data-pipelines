"""The combined transcript the models read: numbered lines of the main transcription, what
only the second one heard, and its wording where the two differ (plan §2)."""

import hashlib
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Sequence
from difflib import SequenceMatcher

from pydantic import BaseModel

from data_pipelines.processing.transcript import TimedText
from data_pipelines.processing.text import clean, comparable_words
from data_pipelines.processing.turns import DiarizationTurn, dominant_speaker, running_ends

# A segment of the second transcription is a line of its own when at least this share of
# its time has no text in the main one.
UNHEARD_SHARE = 0.6
# The two transcriptions time the same word up to about this much apart.
TIMING_MS = 700


class Line(BaseModel):
    number: int
    start_ms: int
    end_ms: int
    # "S1" spoke the most in the lesson, which is nearly always the rabbi. None: diarization
    # heard nobody.
    speaker: str | None
    text: str
    # The second transcription's wording, where it differs.
    other: str | None = None
    # Only the second transcription has it.
    from_second: bool = False


class LessonText(BaseModel):
    lesson_id: int
    series_slug: str
    # Configuration names; None when a lesson has only one transcription to read.
    main: str
    second: str | None
    lines: list[Line]

    @property
    def text_id(self) -> str:
        """Stands for exactly these lines: items refer to them by number."""
        lines = "\n".join(line.model_dump_json() for line in self.lines)
        return f"{self.lesson_id}-{hashlib.sha256(lines.encode()).hexdigest()[:10]}"


def _tokens(texts: Sequence[str]) -> tuple[list[str], list[str], list[int]]:
    """Written words, the same words as compared, and where each text's words begin."""
    written, compared, starts = [], [], []
    for text in texts:
        starts.append(len(written))
        for word in text.split():
            if key := "".join(comparable_words(word)):
                written.append(word)
                compared.append(key)
    return written, compared, [*starts, len(written)]


def _positions(main: list[str], second: list[str]) -> list[int]:
    """For each position between words of `main`, the matching one in `second`. Inside a
    passage that differs, in proportion."""
    at = [0] * (len(main) + 1)
    for _, a1, a2, b1, b2 in SequenceMatcher(None, main, second, autojunk=False).get_opcodes():
        for i in range(a1, a2):
            at[i] = b1 + (i - a1) * (b2 - b1) // (a2 - a1)
    # Whatever comes before the first match or after the last belongs to the ends.
    at[0], at[len(main)] = 0, len(second)
    return at


def _covered_ms(segment: TimedText, others: Sequence[TimedText], starts: Sequence[int]) -> int:
    """How much of the segment's time the others have text for."""
    covered, until = 0, segment.start_ms
    for other in others[max(0, bisect_right(starts, segment.start_ms) - 3) :]:
        if other.start_ms - TIMING_MS >= segment.end_ms:
            break
        begin, end = max(other.start_ms - TIMING_MS, until), min(other.end_ms + TIMING_MS, segment.end_ms)
        if end > begin:
            covered, until = covered + end - begin, end
    return covered


def speech_by_speaker(turns: Sequence[DiarizationTurn]) -> dict[str, int]:
    """In ms, by diarization's own names."""
    spoke: dict[str, int] = defaultdict(int)
    for turn in turns:
        spoke[turn.speaker] += turn.end_ms - turn.start_ms
    return spoke


def speaker_names(turns: Sequence[DiarizationTurn]) -> dict[str, str]:
    """Diarization's names → "S1" for whoever speaks the most, and so on, in that order."""
    spoke = speech_by_speaker(turns)
    return {speaker: f"S{i}" for i, speaker in enumerate(sorted(spoke, key=lambda s: -spoke[s]), start=1)}


def build_lines(
    main: Sequence[TimedText], second: Sequence[TimedText], turns: Sequence[DiarizationTurn]
) -> list[Line]:
    main = sorted((s for s in main if clean(s.text)), key=lambda s: s.start_ms)
    second = sorted((s for s in second if clean(s.text)), key=lambda s: s.start_ms)
    starts = [s.start_ms for s in main]
    heard, unheard = [], []
    for s in second:
        covered = _covered_ms(s, main, starts)
        (unheard if covered < (1 - UNHEARD_SHARE) * max(1, s.end_ms - s.start_ms) else heard).append(s)

    _, said, line_starts = _tokens([s.text for s in main])
    other_written, other_said, _ = _tokens([s.text for s in heard])
    at = _positions(said, other_said)

    ordered_turns = sorted(turns, key=lambda t: t.start_ms)
    ends, names = running_ends(ordered_turns), speaker_names(turns)

    def line(segment: TimedText, other: str | None, from_second: bool) -> Line:
        speaker = dominant_speaker(segment.start_ms, segment.end_ms, ordered_turns, ends)
        return Line(
            number=0,
            start_ms=segment.start_ms,
            end_ms=segment.end_ms,
            speaker=names[speaker] if speaker else None,
            text=clean(segment.text),
            other=other,
            from_second=from_second,
        )

    lines = [line(s, None, True) for s in unheard]
    for i, segment in enumerate(main):
        first, last = line_starts[i], line_starts[i + 1]
        differs = bool(heard) and said[first:last] != other_said[at[first] : at[last]]
        lines.append(line(segment, clean(" ".join(other_written[at[first] : at[last]])) if differs else None, False))
    lines.sort(key=lambda x: (x.start_ms, x.end_ms))
    return [x.model_copy(update={"number": n}) for n, x in enumerate(lines, start=1)]
