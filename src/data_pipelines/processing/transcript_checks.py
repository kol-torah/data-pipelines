"""Whether a transcription can be trusted, without listening: it has about as many words as
speech has, its times are right, and speech wasn't left without text.

Pure. Every threshold is in CheckThresholds (`[audio.checks]` in config.toml). Nothing is
corrected here: every lesson is transcribed by two models, and what one leaves out the
other usually has (documents/pipelines/audio.md).
"""

import random
import re
import statistics
from collections.abc import Sequence
from difflib import SequenceMatcher

from pydantic import BaseModel

from data_pipelines.processing.text import words
from data_pipelines.processing.transcript import RawTranscription, SectionKind, TimedText, place_segments, timed_words
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window


class CheckThresholds(BaseModel):
    # Repetition: an n-gram (n ≤ repetition_max_ngram) repeated back to back at least
    # repetition_min_repeats times, covering at least repetition_min_share of the words.
    repetition_max_ngram: int = 6
    repetition_min_repeats: int = 4
    repetition_min_share: float = 0.3
    # Or one character held this many times in a row: "אהההההה…" is one word, so the
    # n-gram rule can't see it (lesson 13, window 77: one word over 19 s).
    repetition_max_char_run: int = 8
    # Gaps: diarized speech with no segment over it, at least this long in all.
    gap_min_ms: int = 2_500
    # Stretches closer than this with no text between them are one gap.
    gap_join_ms: int = 1_000
    # One clip in every stretch of this length.
    clip_every_ms: int = 120_000
    clip_ms: int = 12_000
    clip_max_offset_ms: int = 3_000
    # How far around the clip the transcription is searched for its words.
    clip_search_ms: int = 60_000
    clip_min_match_share: float = 0.5
    # Fewer words than this and a clip proves nothing either way.
    clip_min_words: int = 5
    # More than this share of the clips not found, or in the wrong place, is a fault of the
    # transcription. Fewer are the clips' own: cut in mid-sentence, a clip may loop or lose
    # its first words (12 of 68 transcriptions had one or two in the wrong place, and in
    # all 12 the transcription was right).
    clip_max_bad_share: float = 0.2
    # A Q&A lesson has about 100 words per minute of audio (lesson 13: 105); a silent or
    # broken file has none (lesson 1847).
    min_words_per_minute: float = 20.0


class TranscriptionCheck(BaseModel):
    words_per_minute: float
    clips: int
    clips_not_found: int
    # Found, but in the wrong place.
    clips_misplaced: int

    def problems(self, thresholds: CheckThresholds) -> list[str]:
        """Why the transcription shouldn't be used; empty if it can."""
        if self.words_per_minute < thresholds.min_words_per_minute:
            return [f"only {self.words_per_minute:.0f} words a minute"]
        found = []
        tolerated = thresholds.clip_max_bad_share * self.clips
        if self.clips_misplaced > tolerated:
            found.append(f"times are off at {self.clips_misplaced} of {self.clips} places")
        if self.clips_not_found > tolerated:
            found.append(f"text not found at {self.clips_not_found} of {self.clips} places")
        return found


def check(raw: RawTranscription, thresholds: CheckThresholds) -> TranscriptionCheck:
    segments = raw.segments()
    clips = [
        clip_offset(place_segments(s.start_ms, s.end_ms, s.segments), s.start_ms, segments, thresholds)
        for s in raw.sections
        if s.kind == SectionKind.CLIP
    ]
    return TranscriptionCheck(
        words_per_minute=sum(len(words(s.text)) for s in segments) / max(raw.decoded_duration_ms / 60_000, 1e-9),
        clips=len(clips),
        clips_not_found=clips.count(None),
        clips_misplaced=sum(c is not None and abs(c) > thresholds.clip_max_offset_ms for c in clips),
    )


def missed_speech(
    turns: Sequence[DiarizationTurn], transcriptions: Sequence[RawTranscription], thresholds: CheckThresholds
) -> list[tuple[int, int]]:
    """Speech that none of the transcriptions has text for. A window that is only a loop
    says nothing: that is what Whisper makes of speech it couldn't hear."""
    heard = [
        (s.start_ms, s.end_ms)
        for raw in transcriptions
        for _, placed in raw.said_in_windows()
        if not is_loop([s.text for s in placed], thresholds)
        for s in placed
        if words(s.text)
    ]
    return speech_gaps(turns, heard, thresholds)


def is_loop(texts: Sequence[str], thresholds: CheckThresholds) -> bool:
    return _is_repetitive([w for t in texts for w in words(t)], thresholds) or _has_char_run(texts, thresholds)


def _has_char_run(texts: Sequence[str], thresholds: CheckThresholds) -> bool:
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


def speech_gaps(
    turns: Sequence[DiarizationTurn], segments: Sequence[tuple[int, int]], thresholds: CheckThresholds
) -> list[tuple[int, int]]:
    """Diarized speech that no segment covers: stretches with at least gap_min_ms of
    speech between them, joined when they are close and nothing was transcribed in
    between."""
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
            last = joined[-1][-1][1]
            text_between = any(s < start and e > last for s, e in covered)
            if start - last < thresholds.gap_join_ms and not text_between:
                joined[-1].append((start, end))
                continue
        joined.append([(start, end)])
    return [
        (parts[0][0], parts[-1][1]) for parts in joined if sum(e - s for s, e in parts) >= thresholds.gap_min_ms
    ]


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


def clip_offset(
    clip: list[TimedText], at_ms: int, segments: list[TimedText], thresholds: CheckThresholds
) -> int | None:
    """How far the transcription's times are from the clip's, in ms; None if the clip's
    words aren't there. Each word gets a time interpolated inside its segment, on both
    sides; the offset is the median difference over the matched words, so a segment-level
    smear on either side mostly cancels. A clip with too few words to tell counts as in
    place."""
    clip_words = timed_words(clip)
    if len(clip_words) < thresholds.clip_min_words:
        return 0
    lo, hi = at_ms - thresholds.clip_search_ms, at_ms + thresholds.clip_ms + thresholds.clip_search_ms
    nearby = timed_words([s for s in segments if s.end_ms >= lo and s.start_ms <= hi])
    matcher = SequenceMatcher(None, [w for w, _ in clip_words], [w for w, _ in nearby], autojunk=False)
    offsets = [
        nearby[block.b + k][1] - clip_words[block.a + k][1]
        for block in matcher.get_matching_blocks()
        for k in range(block.size)
    ]
    if len(offsets) < thresholds.clip_min_match_share * len(clip_words):
        return None
    return round(statistics.median(offsets))
