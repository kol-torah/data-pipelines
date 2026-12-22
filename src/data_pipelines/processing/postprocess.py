"""What the models said → the transcript (m1-transcripts-plan.md §5.6). Pure: no model, no
audio, seconds for the whole pilot, so a changed rule or threshold is a rerun of this
alone.

It chooses between the attempts at each section, puts recovered speech in its place,
marks what isn't speech, checks the timing and gives the status. A section that is still
bad, and was not yet tried with the most effort there is, becomes a SectionRequest: the
transcription stage does those, and post-processing runs again.
"""

from collections import defaultdict
from dataclasses import dataclass

from data_pipelines.processing.text import words
from data_pipelines.processing.transcript import (
    CheckStatus,
    ClipCheck,
    Problem,
    RawSection,
    RawSegment,
    RawTranscription,
    Section,
    SectionKind,
    SectionRequest,
    WindowCheck,
    WindowedSegment,
    WindowedTranscript,
)
from data_pipelines.processing.transcript_checks import (
    RETRYABLE,
    CheckThresholds,
    is_known,
    is_loop,
    match_clip,
    needs_retry,
    place_segments,
    speech_gaps,
    speech_ms,
    transcript_status,
    window_problems,
    words_per_minute,
)
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window


@dataclass(frozen=True)
class Postprocessed:
    transcript: WindowedTranscript
    status: CheckStatus
    # Sections to transcribe again. While there are any, the transcript isn't final.
    requests: list[SectionRequest]


@dataclass(frozen=True)
class _Attempt:
    effort: int
    config_name: str
    segments: list[RawSegment]


class _Attempts:
    """The attempts above effort 1 at each section, and what to ask for next."""

    def __init__(self, retries: list[RawTranscription], max_effort: int) -> None:
        self._max_effort = max_effort
        self._by_section: dict[tuple[SectionKind, int, int], list[_Attempt]] = defaultdict(list)
        for retry in sorted(retries, key=lambda r: r.effort):
            for section in retry.sections:
                self._by_section[section.key].append(_Attempt(retry.effort, retry.config_name, section.segments))
        self.requests: list[SectionRequest] = []

    def at(self, section: Section) -> list[_Attempt]:
        return self._by_section.get(section.key, [])

    def ask(self, section: Section, reason: Problem | None) -> bool:
        """Ask for the next effort at a section, if there is one."""
        effort = max((a.effort for a in self.at(section)), default=1) + 1
        if effort > self._max_effort:
            return False
        self.requests.append(
            SectionRequest(
                kind=section.kind, start_ms=section.start_ms, end_ms=section.end_ms, effort=effort, reason=reason or "clip"
            )
        )
        return True


def postprocess(
    whole: RawTranscription,
    retries: list[RawTranscription],
    turns: list[DiarizationTurn],
    thresholds: CheckThresholds,
    *,
    max_effort: int,
) -> Postprocessed:
    attempts = _Attempts(retries, max_effort)
    first = {s.key: s for s in whole.sections}
    segments, checks, waiting = _windows(whole.windows, first, attempts, turns, thresholds)
    segments, gap_checks = _fill_gaps(whole, segments, attempts, turns, waiting, thresholds)
    # A clip that isn't found may only be waiting for the text it should be found in.
    clips_final = not attempts.requests
    clips = [
        _check_clip(s, attempts, segments, thresholds, ask=clips_final)
        for s in whole.sections
        if s.kind == SectionKind.CLIP
    ]
    transcript = WindowedTranscript(
        config_name=whole.config_name,
        config=whole.config,
        windows=whole.windows,
        segments=segments,
        window_checks=sorted([*checks, *gap_checks], key=lambda c: (c.window, c.problem)),
        clip_checks=clips,
        decoded_duration_ms=whole.decoded_duration_ms,
        elapsed_s=whole.elapsed_s + sum(r.elapsed_s for r in retries),
        device=whole.device,
    )
    return Postprocessed(transcript, status_of(transcript, turns, thresholds), attempts.requests)


def status_of(transcript: WindowedTranscript, turns: list[DiarizationTurn], thresholds: CheckThresholds) -> CheckStatus:
    speech = {w.index: speech_ms(w, turns) for w in transcript.windows}
    rate = words_per_minute(transcript.segments, transcript.decoded_duration_ms)
    # A loop where nobody speaks isn't lost speech, so it says nothing against the
    # transcript.
    no_speech = {s.window for s in transcript.segments if s.no_speech}
    checks = [c for c in transcript.window_checks if c.window not in no_speech]
    return transcript_status(checks, transcript.clip_checks, speech, thresholds, words_per_min=rate)


def _windows(
    windows: list[Window],
    first: dict[tuple[SectionKind, int, int], RawSection],
    attempts: _Attempts,
    turns: list[DiarizationTurn],
    thresholds: CheckThresholds,
) -> tuple[list[WindowedSegment], list[WindowCheck], set[int]]:
    """The best attempt at each window; what was wrong with the first; and the windows
    waiting for another."""
    segments: list[WindowedSegment] = []
    checks: list[WindowCheck] = []
    waiting: set[int] = set()
    for w in windows:
        section = Section(kind=SectionKind.WINDOW, start_ms=w.start_ms, end_ms=w.end_ms)
        speech = speech_ms(w, turns)
        kept = first[section.key].segments
        found = problems = window_problems(w, kept, speech, thresholds)
        resolved = not needs_retry(w, kept, problems, speech, thresholds)
        if not resolved:
            retried_with = None
            for attempt in attempts.at(section):
                retried_with = attempt.config_name
                after = window_problems(w, attempt.segments, speech, thresholds)
                resolved = not needs_retry(w, attempt.segments, after, speech, thresholds)
                # Still too few words, but more than there were, and nothing else wrong.
                better = not RETRYABLE & {*problems, *after} and _word_count(attempt.segments) > _word_count(kept)
                if resolved or better:
                    kept, problems = attempt.segments, after
                if resolved:
                    break
            if not resolved and attempts.ask(section, found[0]):
                waiting.add(w.index)
            checks.extend(
                WindowCheck(window=w.index, problem=p, retried_with=retried_with, resolved=resolved)
                for p in found
                # Judged below, on the text that is kept.
                if p != "word_rate" or not (resolved and "word_rate" in problems)
            )
        # Too many words is marked and not retried: it is usually a fast speaker.
        if resolved and "word_rate" in problems:
            checks.append(WindowCheck(window=w.index, problem="word_rate", retried_with=None, resolved=False))
        no_speech = w.source == "uncovered" and is_loop([s.text for s in kept], thresholds)
        segments.extend(
            WindowedSegment(
                index=len(segments) + i, window=w.index, start_ms=start, end_ms=end, text=text, no_speech=no_speech
            )
            for i, (start, end, text) in enumerate(place_segments(w, kept))
        )
    return segments, checks, waiting


def _fill_gaps(
    whole: RawTranscription,
    segments: list[WindowedSegment],
    attempts: _Attempts,
    turns: list[DiarizationTurn],
    waiting: set[int],
    thresholds: CheckThresholds,
) -> tuple[list[WindowedSegment], list[WindowCheck]]:
    """Speech that got no text: Whisper skips a stretch inside a window, often after
    music, that it transcribes when given nothing else. What such a gap gave when it was
    transcribed alone goes in its place."""
    pad, reach = thresholds.gap_pad_ms, thresholds.gap_known_search_ms
    added: list[WindowedSegment] = []
    checks: dict[int, WindowCheck] = {}
    for start, end in speech_gaps(turns, [(s.start_ms, s.end_ms) for s in segments], thresholds):
        # The window with most of the gap in it.
        home = max(whole.windows, key=lambda w: min(end, w.end_ms) - max(start, w.start_ms)).index
        if home in waiting:
            continue  # its next attempt may fill the gap
        section = Section(
            kind=SectionKind.GAP, start_ms=max(0, start - pad), end_ms=min(whole.decoded_duration_ms, end + pad)
        )
        heard = Window(index=home, start_ms=section.start_ms, end_ms=section.end_ms, source="diarization", speakers=[])
        placed: list[tuple[int, int, str]] = []
        retried_with = None
        for attempt in attempts.at(section):
            retried_with = attempt.config_name
            if not is_loop([s.text for s in attempt.segments], thresholds):
                placed = [p for p in place_segments(heard, attempt.segments) if words(p[2])]
            if placed:
                break
        if not placed:
            attempts.ask(section, "gap")
        around = [s.text for s in segments if s.end_ms > start - reach and s.start_ms < end + reach]
        added.extend(
            WindowedSegment(
                index=0, window=home, start_ms=min(max(s, start), end), end_ms=min(max(e, start), end), text=t, filled=True
            )
            for s, e, t in placed
            if not is_known(t, around, thresholds)
        )
        earlier = checks.get(home)
        checks[home] = WindowCheck(
            window=home,
            problem="gap",
            retried_with=retried_with or (earlier.retried_with if earlier else None),
            resolved=bool(placed) and (earlier is None or earlier.resolved),
        )
    ordered = sorted([*segments, *added], key=lambda s: (s.start_ms, s.end_ms))
    return [s.model_copy(update={"index": i}) for i, s in enumerate(ordered)], list(checks.values())


def _check_clip(
    section: RawSection, attempts: _Attempts, segments: list[WindowedSegment], thresholds: CheckThresholds, *, ask: bool
) -> ClipCheck:
    """A clip that isn't found says "look here", not which side is wrong: lesson 1852's
    clip was the bad one, and its transcript right. So it too gets another attempt."""

    def check(raw: list[RawSegment]) -> ClipCheck:
        heard = Window(index=-1, start_ms=section.start_ms, end_ms=section.end_ms, source="uncovered", speakers=[])
        return match_clip(section.start_ms, place_segments(heard, raw), segments, thresholds)

    result = check(section.segments)
    if result.matched:
        return result
    for attempt in attempts.at(section):
        again = check(attempt.segments)
        if again.matched:
            return again
    if ask:
        attempts.ask(section, None)
    return result


def _word_count(segments: list[RawSegment]) -> int:
    return sum(len(words(s.text)) for s in segments)
