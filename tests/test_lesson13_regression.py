"""Lesson 13: the long-form transcript's shift, and the windowed transcript's shape
(m1-transcripts-plan.md §10). Recorded data, no audio."""

import gzip
import json
from pathlib import Path

from data_pipelines.processing.compare import TimedText, offset_by_period, word_offsets
from data_pipelines.processing.transcript import WindowedTranscript
from data_pipelines.processing.transcript_checks import CheckThresholds, RawSegment, window_problems

FIXTURES = Path(__file__).parent / "fixtures" / "lesson13"


def load(name: str) -> object:
    with gzip.open(FIXTURES / name, "rt", encoding="utf-8") as f:
        return json.load(f)


def windowed() -> WindowedTranscript:
    return WindowedTranscript.model_validate(load("windowed_transcript.json.gz"))


def test_the_long_form_transcript_is_about_29_s_early_throughout() -> None:
    longform = [TimedText(s["start_ms"], s["end_ms"], s["text"]) for s in load("lab_longform_transcript.json.gz")["segments"]]  # type: ignore[index]
    reference = [TimedText(s.start_ms, s.end_ms, s.text) for s in windowed().segments]
    periods = offset_by_period(word_offsets(reference, longform))
    assert len(periods) == 12  # every 5 minutes of the 58
    assert all(-31_000 <= offset <= -28_000 for offset in periods.values()), periods


def test_the_windowed_transcript_is_well_formed() -> None:
    transcript = windowed()
    assert [s.index for s in transcript.segments] == list(range(len(transcript.segments)))
    windows = {w.index: w for w in transcript.windows}
    previous = 0
    for segment in transcript.segments:
        window = windows[segment.window]
        assert window.start_ms <= segment.start_ms <= segment.end_ms <= window.end_ms
        assert segment.start_ms >= previous
        previous = segment.start_ms
    assert all(c.matched for c in transcript.clip_checks)


def test_the_recorded_problem_windows_are_still_caught() -> None:
    transcript = windowed()
    checks = {(c.window, c.problem): c for c in transcript.window_checks}
    assert not checks[(0, "repetition")].resolved
    assert checks[(77, "repetition")].resolved
    # Window 0's stored text is the loop; the checks as they are now must still see it.
    window = transcript.windows[0]
    loop = [RawSegment(s.start_ms - window.start_ms, s.end_ms - window.start_ms, s.text) for s in transcript.segments if s.window == 0]
    assert "repetition" in window_problems(window, loop, window.end_ms - window.start_ms, CheckThresholds())
