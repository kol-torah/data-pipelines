"""Integrity checks on a windowed transcript (m1-transcripts-plan.md §5.4).

Pure. Every threshold is in CheckThresholds (`[audio.checks]` in config.toml). They
start as guesses and are set from the pilot; until then the window checks only flag,
and only the clips and a near-empty text can fail a transcript.
"""

import random
import re
import statistics
from difflib import SequenceMatcher

from pydantic import BaseModel

from data_pipelines.processing.compare import TimedText, timed_words
from data_pipelines.processing.text import words
from data_pipelines.processing.transcript import (
    CheckStatus,
    ClipCheck,
    Problem,
    RawSegment,
    WindowCheck,
    WindowedSegment,
)
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window

# Problems worth another attempt with more effort. So is too low a word rate, a
# lost stretch (lesson 4795, window 49: most of a caller's question); see needs_retry.
# Too high a rate is only marked: it is usually a fast speaker.
RETRYABLE: frozenset[Problem] = frozenset({"timestamps", "repetition", "empty"})


class CheckThresholds(BaseModel):
    # A segment may end this far past its window before its timestamps count as broken.
    timestamp_tolerance_ms: int = 500
    # Repetition: an n-gram (n ≤ repetition_max_ngram) repeated back to back at least
    # repetition_min_repeats times, covering at least repetition_min_share of the words.
    repetition_max_ngram: int = 6
    repetition_min_repeats: int = 4
    repetition_min_share: float = 0.3
    # Or one character held this many times in a row: "אהההההה…" is one word, so the
    # n-gram rule can't see it (lesson 13, window 77: one word over 19 s).
    repetition_max_char_run: int = 8
    # Words per second of diarized speech, judged only on windows with enough speech.
    min_words_per_s: float = 0.5
    max_words_per_s: float = 6.0
    word_rate_min_speech_ms: int = 3_000
    # Gaps: diarized speech with no segment over it, at least this long in all.
    gap_min_ms: int = 2_500
    # Stretches closer than this with no text between them are one gap.
    gap_join_ms: int = 1_000
    # Added on both sides of a gap when it is transcribed alone.
    gap_pad_ms: int = 300
    # A longer gap is transcribed in pieces of this length.
    gap_max_ms: int = 25_000
    # Text found in a gap is dropped when this share of it is in the segments around
    # the gap: then the words were there and only their times were off.
    gap_known_share: float = 0.6
    gap_known_search_ms: int = 10_000
    # Clips.
    # One clip in every stretch of this length.
    clip_every_ms: int = 120_000
    clip_ms: int = 12_000
    clip_max_offset_ms: int = 3_000
    # How far around the clip the transcript is searched for its words.
    clip_search_ms: int = 60_000
    clip_min_match_share: float = 0.5
    # Fewer words than this and a clip proves nothing either way.
    clip_min_words: int = 5
    # Fail a transcript when more than this share of its clips aren't found.
    clip_max_missing_share: float = 0.2
    # Fail a transcript with fewer words than this per minute of audio. A Q&A lesson has
    # about 100 (lesson 13: 105); a silent or broken file has none (lesson 1847).
    min_words_per_minute: float = 20.0
    # Fail a transcript when more than this share of its speech is in unresolved
    # windows. None until the pilot sets it: unresolved windows only flag.
    max_unresolved_share: float | None = None


def speech_ms(window: Window, turns: list[DiarizationTurn]) -> int:
    """Diarized speech inside the window (overlaps counted once); all of it for an
    uncovered window, which has no turns but was made because it sounded like speech."""
    if window.source == "uncovered":
        return window.end_ms - window.start_ms
    spans = sorted(
        (max(t.start_ms, window.start_ms), min(t.end_ms, window.end_ms))
        for t in turns
        if t.start_ms < window.end_ms and t.end_ms > window.start_ms
    )
    total, reach = 0, window.start_ms
    for start, end in spans:
        start = max(start, reach)
        if end > start:
            total += end - start
            reach = end
    return total


def window_problems(
    window: Window, segments: list[RawSegment], speech: int, thresholds: CheckThresholds
) -> list[Problem]:
    problems: list[Problem] = []
    if _bad_timestamps(window, segments, thresholds):
        problems.append("timestamps")
    text_words = [w for s in segments for w in words(s.text)]
    if window.source == "diarization" and not text_words:
        problems.append("empty")
    if is_loop([s.text for s in segments], thresholds):
        problems.append("repetition")
    if speech >= thresholds.word_rate_min_speech_ms and text_words:
        rate = len(text_words) / (speech / 1000)
        # An uncovered window was cut on loudness alone, and is often music with a few
        # stray words: little text there is the expected outcome, so only a rate too
        # high counts (lesson 5391, windows 9 and 11).
        too_slow = window.source == "diarization" and rate < thresholds.min_words_per_s
        if too_slow or rate > thresholds.max_words_per_s:
            problems.append("word_rate")
    return problems


def is_slow(window: Window, segments: list[RawSegment], speech: int, thresholds: CheckThresholds) -> bool:
    """Too few words for the diarized speech in the window: some of it was probably
    skipped."""
    n_words = sum(len(words(s.text)) for s in segments)
    return (
        window.source == "diarization"
        and speech >= thresholds.word_rate_min_speech_ms
        and n_words / (speech / 1000) < thresholds.min_words_per_s
    )


def needs_retry(
    window: Window, segments: list[RawSegment], problems: list[Problem], speech: int, thresholds: CheckThresholds
) -> bool:
    return bool(RETRYABLE & set(problems)) or is_slow(window, segments, speech, thresholds)


def is_loop(texts: list[str], thresholds: CheckThresholds) -> bool:
    return (
        _is_repetitive([w for t in texts for w in words(t)], thresholds)
        or _has_char_run(texts, thresholds)
    )


def _bad_timestamps(window: Window, segments: list[RawSegment], thresholds: CheckThresholds) -> bool:
    length = window.end_ms - window.start_ms
    tolerance = thresholds.timestamp_tolerance_ms
    previous_end = 0
    for i, segment in enumerate(segments):
        start, end = segment.start_ms, segment.end_ms
        # Whisper often leaves the last segment open when speech runs to the window's
        # end; that is filled in, not a fault. Any other missing time is.
        if end is None and i == len(segments) - 1:
            end = length
        if start is None or end is None:
            return True
        # Segments follow one another: one starting well before the last ended is a
        # decoding fault.
        if start < previous_end - tolerance or end < start or start < 0 or end > length + tolerance:
            return True
        previous_end = end
    return False


def _has_char_run(texts: list[str], thresholds: CheckThresholds) -> bool:
    # Letters only: a number like 1000000000 is not a loop.
    run = re.compile(r"([^\W\d_])\1{%d,}" % thresholds.repetition_max_char_run)
    return any(run.search(t) for t in texts)


def _is_repetitive(text_words: list[str], thresholds: CheckThresholds) -> bool:
    n_words = len(text_words)
    for n in range(1, thresholds.repetition_max_ngram + 1):
        i = 0
        while i + n <= n_words:
            gram = text_words[i : i + n]
            repeats = 1
            while text_words[i + repeats * n : i + (repeats + 1) * n] == gram:
                repeats += 1
            if repeats >= thresholds.repetition_min_repeats and n * repeats / n_words >= thresholds.repetition_min_share:
                return True
            i += max(1, (repeats - 1) * n) if repeats > 1 else 1
    return False


def place_segments(window: Window, raw: list[RawSegment]) -> list[tuple[int, int, str]]:
    """Window-relative segments → absolute (start_ms, end_ms, text), missing times filled
    from their neighbours and everything clamped into the window. Empty texts dropped."""
    length = window.end_ms - window.start_ms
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
        placed.append((window.start_ms + start, window.start_ms + end, segment.text.strip()))
        previous_end = end
    return placed


def speech_gaps(
    turns: list[DiarizationTurn], segments: list[tuple[int, int]], thresholds: CheckThresholds
) -> list[tuple[int, int]]:
    """Diarized speech that no segment covers: stretches with at least gap_min_ms of
    speech between them, joined when they are close and nothing was transcribed in
    between, and cut to gap_max_ms."""
    covered = sorted(segments)
    bare: list[tuple[int, int]] = []
    reach = 0
    for start, end in sorted((t.start_ms, t.end_ms) for t in turns):
        at, reach = max(start, reach), max(end, reach)
        for s, e in covered:
            if e <= at:
                continue
            if s >= end:
                break
            if s > at:
                bare.append((at, s))
            at = e
        if at < end:
            bare.append((at, end))

    joined: list[list[tuple[int, int]]] = []
    for start, end in bare:
        if joined:
            first, last = joined[-1][0][0], joined[-1][-1][1]
            text_between = any(s < start and e > last for s, e in covered)
            if start - last < thresholds.gap_join_ms and end - first <= thresholds.gap_max_ms and not text_between:
                joined[-1].append((start, end))
                continue
        joined.append([(start, end)])
    return [
        (at, min(at + thresholds.gap_max_ms, parts[-1][1]))
        for parts in joined
        if sum(e - s for s, e in parts) >= thresholds.gap_min_ms
        for at in range(parts[0][0], parts[-1][1], thresholds.gap_max_ms)
    ]


def is_known(text: str, around: list[str], thresholds: CheckThresholds) -> bool:
    """Whether a gap's text is already in the segments around it."""
    ours, theirs = words(text), [w for t in around for w in words(t)]
    if not ours:
        return True
    known = sum(b.size for b in SequenceMatcher(None, ours, theirs, autojunk=False).get_matching_blocks())
    return known / len(ours) >= thresholds.gap_known_share


def choose_clip_points(windows: list[Window], duration_ms: int, seed: int, thresholds: CheckThresholds) -> list[int]:
    """Clip starts: one in every clip_every_ms of the lesson, in a diarized window drawn
    at random among those that start there. Each is in the middle half of its window, so
    a clip never lines up with a window boundary and re-transcribing it isn't the same
    computation as the window. Seeded per lesson and file, so a rerun checks the same
    places."""
    rng = random.Random(seed)
    stretches: dict[int, list[Window]] = {}
    for w in windows:
        if w.source == "diarization" and w.start_ms + thresholds.clip_ms <= duration_ms:
            stretches.setdefault(w.start_ms // thresholds.clip_every_ms, []).append(w)
    points = []
    for _, candidates in sorted(stretches.items()):
        w = rng.choice(candidates)
        at = w.start_ms + round((w.end_ms - w.start_ms) * rng.uniform(0.25, 0.75))
        points.append(min(at, duration_ms - thresholds.clip_ms))
    return points


def match_clip(
    at_ms: int, clip: list[tuple[int, int, str]], segments: list[WindowedSegment], thresholds: CheckThresholds
) -> ClipCheck:
    """Find the clip's words in the transcript around at_ms. `clip` is the clip's own
    transcription, placed at absolute times. Each word gets a time interpolated inside its
    segment, on both sides; the offset is the median difference over the matched words,
    so a segment-level smear on either side mostly cancels."""
    clip_words = timed_words([TimedText(*c) for c in clip])
    lo, hi = at_ms - thresholds.clip_search_ms, at_ms + thresholds.clip_ms + thresholds.clip_search_ms
    nearby = timed_words([TimedText(s.start_ms, s.end_ms, s.text) for s in segments if s.end_ms >= lo and s.start_ms <= hi])
    if len(clip_words) < thresholds.clip_min_words:
        return ClipCheck(at_ms=at_ms, expected_offset_ms=None, matched=True, clip_words=len(clip_words), matched_share=0.0)

    matcher = SequenceMatcher(None, [w for w, _ in clip_words], [w for w, _ in nearby], autojunk=False)
    offsets = [
        nearby[block.b + k][1] - clip_words[block.a + k][1]
        for block in matcher.get_matching_blocks()
        for k in range(block.size)
    ]
    share = len(offsets) / len(clip_words)
    offset = round(statistics.median(offsets)) if offsets else None
    matched = (
        share >= thresholds.clip_min_match_share
        and offset is not None
        and abs(offset) <= thresholds.clip_max_offset_ms
    )
    return ClipCheck(
        at_ms=at_ms,
        expected_offset_ms=offset if share >= thresholds.clip_min_match_share else None,
        matched=matched,
        clip_words=len(clip_words),
        matched_share=round(share, 3),
    )


def words_per_minute(segments: list[WindowedSegment], duration_ms: int) -> float:
    return sum(len(words(s.text)) for s in segments) / max(duration_ms / 60_000, 1e-9)


def transcript_status(
    window_checks: list[WindowCheck],
    clip_checks: list[ClipCheck],
    speech_by_window: dict[int, int],
    thresholds: CheckThresholds,
    *,
    words_per_min: float,
) -> CheckStatus:
    if words_per_min < thresholds.min_words_per_minute:
        return CheckStatus.FAILED
    # Found, but in the wrong place.
    if any(not c.matched and c.expected_offset_ms is not None for c in clip_checks):
        return CheckStatus.FAILED
    # Not found says "listen here": it may be the clip that is wrong (lesson 1852). Many
    # of them are the transcript.
    missing = sum(not c.matched for c in clip_checks)
    if missing > thresholds.clip_max_missing_share * len(clip_checks):
        return CheckStatus.FAILED
    unresolved = {c.window for c in window_checks if not c.resolved}
    if not unresolved:
        return CheckStatus.FLAGGED if missing else CheckStatus.PASSED
    if thresholds.max_unresolved_share is not None:
        total = sum(speech_by_window.values()) or 1
        share = sum(speech_by_window[w] for w in unresolved) / total
        if share > thresholds.max_unresolved_share:
            return CheckStatus.FAILED
    return CheckStatus.FLAGGED
