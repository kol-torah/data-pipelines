"""Whether a transcription can be trusted (processing/transcript_checks.py), and
transcribing a lesson window by window (processing/transcription.py), without a model."""

from collections.abc import Iterator, Sequence

import numpy as np
import pytest
import torch

from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio, ms_to_samples
from data_pipelines.processing.text import clean, words
from data_pipelines.processing.transcript import RawSegment, RawTranscription, SectionKind, TimedText, place_segments
from data_pipelines.processing.transcript_checks import (
    CheckThresholds,
    TranscriptionCheck,
    check,
    choose_clip_points,
    clip_offset,
    is_loop,
    missed_speech,
    speech_gaps,
)
from data_pipelines.processing.transcription import transcribe_lesson
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window

T = CheckThresholds()
SENTENCE = "השואל שואל אם מותר להדליק נרות חנוכה אחרי השקיעה ביום שישי"


# ---- text ----


def test_clean_removes_direction_marks() -> None:
    assert clean("\u202bהפק נר,  אחד.\u202c") == "הפק נר, אחד."


def test_words_normalise_points_geresh_and_punctuation() -> None:
    assert words("\u202bשָׁלוֹם, ר׳ משה! צה״ל") == ["שלום", "ר", "משה", 'צה"ל']


# ---- loops ----


@pytest.mark.parametrize(
    "text",
    [
        "אה, " * 25 + "תהיי יישובי טוב.",  # lesson 13, its first window
        "אני אומר לך " * 6,
        "א" + "ה" * 200,  # lesson 13: one "word" over 19 s
    ],
)
def test_loops(text: str) -> None:
    assert is_loop([text], T)


def test_ordinary_repeats_are_not_loops() -> None:
    assert not is_loop(["כן כן כן, " + SENTENCE + " 1000000000 שקל"], T)


# ---- placing segments ----


def test_segments_are_offset_by_the_window_filled_and_clamped() -> None:
    segments = [
        RawSegment(None, 2_000, "א"),
        RawSegment(3_000, None, "ב"),
        RawSegment(6_000, None, "ג"),
        RawSegment(8_000, 25_000, "ד"),
        RawSegment(9_000, 9_500, "  "),
    ]
    assert place_segments(10_000, 30_000, segments) == [
        TimedText(10_000, 12_000, "א"),
        TimedText(13_000, 16_000, "ב"),  # open end: the next segment's start
        TimedText(16_000, 18_000, "ג"),
        TimedText(18_000, 30_000, "ד"),  # clamped to the window
    ]


# ---- clips ----


def _windows(n: int, length: int = 20_000) -> list[Window]:
    return [Window(index=i, start_ms=i * length, end_ms=(i + 1) * length, source="diarization", speakers=["A"]) for i in range(n)]


def test_clip_points_are_seeded_and_in_the_middle_of_windows() -> None:
    windows = _windows(30)
    points = choose_clip_points(windows, 600_000, seed=42, thresholds=T)
    assert points == choose_clip_points(windows, 600_000, seed=42, thresholds=T)
    assert points != choose_clip_points(windows, 600_000, seed=43, thresholds=T)
    # One in every two minutes.
    assert [at // 120_000 for at in points] == [0, 1, 2, 3, 4]
    for at in points:
        offset = at % 20_000
        assert 5_000 <= offset <= 15_000


def test_clip_points_avoid_uncovered_windows_and_the_end() -> None:
    windows = _windows(3)
    windows[0] = windows[0].model_copy(update={"source": "uncovered"})
    every_window = T.model_copy(update={"clip_every_ms": 20_000})
    points = choose_clip_points(windows, 60_000, seed=1, thresholds=every_window)
    assert len(points) == 2
    assert all(20_000 <= at <= 48_000 for at in points)


def _script(shift_ms: int = 0) -> list[TimedText]:
    return [
        TimedText(i * 5_000 + shift_ms, i * 5_000 + 4_500 + shift_ms, f"{SENTENCE} מספר {i}") for i in range(40)
    ]


def _clip_from(script: list[TimedText], at: int) -> list[TimedText]:
    return [s for s in script if s.start_ms >= at and s.end_ms <= at + 12_000]


def test_how_far_a_clip_is_from_where_it_was_taken() -> None:
    truth = _script()
    assert clip_offset(_clip_from(truth, 50_000), 50_000, truth, T) == 0
    # Lesson 13's long-form transcript was about 29.5 s early throughout.
    assert clip_offset(_clip_from(truth, 100_000), 100_000, _script(shift_ms=-29_500), T) == -29_500
    other = [TimedText(50_000, 60_000, "דברים אחרים לגמרי שלא נאמרו בשום מקום בתמלול הזה בכלל")]
    assert clip_offset(other, 50_000, truth, T) is None
    # Too few words prove nothing.
    assert clip_offset([TimedText(50_000, 51_000, "כן")], 50_000, truth, T) == 0


def test_problems() -> None:
    fine = TranscriptionCheck(words_per_minute=100, clips=10, clips_not_found=2, clips_misplaced=2)
    assert fine.problems(T) == []
    assert fine.model_copy(update={"clips_misplaced": 3}).problems(T) == ["times are off at 3 of 10 places"]
    assert fine.model_copy(update={"clips_not_found": 3}).problems(T) == ["text not found at 3 of 10 places"]
    # A silent file (lesson 1847): no words, no clips.
    silent = TranscriptionCheck(words_per_minute=0, clips=0, clips_not_found=0, clips_misplaced=0)
    assert silent.problems(T) == ["only 0 words a minute"]


# ---- the whole flow, with a fake model ----

DURATION_MS = 200_000


def position_audio() -> DecodedAudio:
    """Each sample's value is its own position, so a fake transcriber can tell from a
    clip's first sample where in the lesson the clip starts."""
    n = ms_to_samples(DURATION_MS)
    return DecodedAudio(waveform=(torch.arange(n, dtype=torch.float64) / n).to(torch.float32).unsqueeze(0))


Script = list[tuple[int, int, str]]


class FakeTranscriber:
    """Answers from a script of absolute (start_ms, end_ms, text), relative to each
    clip, the way Whisper reports times."""

    device = "cpu"

    def __init__(self, script: Script) -> None:
        self.config = TranscriptionConfig(model_id="fake", beam_size=1)
        self.script = script

    def transcribe(self, clips: Sequence[np.ndarray]) -> Iterator[list[RawSegment]]:
        n = ms_to_samples(DURATION_MS)
        for c in clips:
            start = round(round(float(c[0]) * n) * 1000 / SAMPLE_RATE)
            end = start + round(len(c) * 1000 / SAMPLE_RATE)
            yield [RawSegment(s - start, e - start, t) for s, e, t in self.script if s >= start and e <= end]


def lesson_script() -> tuple[list[DiarizationTurn], Script]:
    turns, script = [], []
    for i in range(36):
        s = 1_000 + i * 5_400
        turns.append(DiarizationTurn(start_ms=s, end_ms=s + 5_000, speaker="AB"[i // 6 % 2]))
        script.append((s + 200, s + 4_800, f"{SENTENCE} מספר {i}"))
    return turns, script


def transcribed(script: Script, turns: list[DiarizationTurn], audio: DecodedAudio | None = None) -> RawTranscription:
    return transcribe_lesson(
        audio or position_audio(),
        turns,
        config_name="a",
        transcriber=FakeTranscriber(script),  # type: ignore[arg-type]
        thresholds=T,
        seed=7,
    )


def test_every_segment_is_at_its_true_time() -> None:
    turns, script = lesson_script()
    progress: list[tuple[int, int]] = []
    raw = transcribe_lesson(
        position_audio(),
        turns,
        config_name="a",
        transcriber=FakeTranscriber(script),  # type: ignore[arg-type]
        thresholds=T,
        seed=7,
        on_progress=lambda done, total: progress.append((done, total)),
    )
    assert progress == [(i, len(raw.sections)) for i in range(len(raw.sections) + 1)]
    # What is stored is JSON.
    raw = RawTranscription.model_validate(raw.model_dump(mode="json"))
    assert [(s.start_ms, s.end_ms, s.text) for s in raw.segments()] == script
    found = check(raw, T)
    assert found.clips == 2 and found.problems(T) == []  # 200 s
    assert missed_speech(turns, [raw], T) == []


def test_wrong_times_are_a_problem() -> None:
    turns, script = lesson_script()
    raw = transcribed(script, turns)
    # The windows' text 5 s late; the clips, transcribed apart, where they are.
    late = [
        s.model_copy(update={"segments": [RawSegment((x.start_ms or 0) + 5_000, (x.end_ms or 0) + 5_000, x.text) for x in s.segments]})
        if s.kind == SectionKind.WINDOW
        else s
        for s in raw.sections
    ]
    assert check(raw.model_copy(update={"sections": late}), T).clips_misplaced > 0


def test_speech_is_missed_only_when_no_transcription_has_it() -> None:
    turns, script = lesson_script()
    lost = transcribed(script[:10] + script[11:], turns)
    [(start, end)] = missed_speech(turns, [lost], T)
    assert start <= script[10][0] and end >= script[10][1]
    assert missed_speech(turns, [lost, transcribed(script, turns)], T) == []


def test_a_window_that_is_only_a_loop_is_missed_speech() -> None:
    turns, script = lesson_script()
    raw = transcribed(script, turns)
    first = raw.windows[0]
    looping = raw.sections[0].model_copy(
        update={"segments": [RawSegment(0, first.end_ms - first.start_ms, "אה, " * 30)]}
    )
    broken = raw.model_copy(update={"sections": [looping, *raw.sections[1:]]})
    missed = missed_speech(turns, [broken], T)
    # Up to the next window's first text.
    assert missed == [(turns[0].start_ms, script[4][0])]
    assert first.end_ms < script[4][0]


def test_a_silent_lesson() -> None:
    raw = transcribed([], [], DecodedAudio(waveform=torch.zeros(1, ms_to_samples(120_000))))
    assert raw.windows == [] and raw.segments() == []
    assert check(raw, T).problems(T) == ["only 0 words a minute"]


# ---- gaps ----


def _turn(start: int, end: int) -> DiarizationTurn:
    return DiarizationTurn(start_ms=start, end_ms=end, speaker="A")


def test_speech_gaps() -> None:
    # Overlapping turns count once; short leftovers are not gaps.
    assert speech_gaps([_turn(0, 10_000), _turn(5_000, 12_000)], [(0, 4_000), (9_000, 11_000)], T) == [(4_000, 9_000)]
    # Lesson 4795: three short stretches with nothing between them are one gap.
    turns = [_turn(0, 2_000), _turn(2_400, 4_000), _turn(4_300, 6_000)]
    assert speech_gaps(turns, [], T) == [(0, 6_000)]
    # Text between them keeps them apart, and each is too short.
    assert speech_gaps(turns, [(1_900, 2_500), (3_900, 4_400)], T) == []
    assert speech_gaps([_turn(0, 30_000)], [], T) == [(0, 30_000)]
