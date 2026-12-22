"""Transcript integrity checks and the windowed transcription flow
(m1-transcripts-plan.md §5.4), without a model."""

import numpy as np
import pytest
import torch
from inmemory import transcribe_lesson

from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio, ms_to_samples
from data_pipelines.processing.text import clean, words
from data_pipelines.processing.transcript import CheckStatus, ClipCheck, WindowCheck, WindowedSegment
from data_pipelines.processing.transcript_checks import (
    CheckThresholds,
    RawSegment,
    choose_clip_points,
    is_known,
    match_clip,
    place_segments,
    speech_gaps,
    speech_ms,
    transcript_status,
    window_problems,
)
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window

T = CheckThresholds()
SENTENCE = "השואל שואל אם מותר להדליק נרות חנוכה אחרי השקיעה ביום שישי"


def window(start: int = 10_000, end: int = 30_000, source: str = "diarization") -> Window:
    return Window(index=0, start_ms=start, end_ms=end, source=source, speakers=["A"])  # type: ignore[arg-type]


def seg(start: int | None, end: int | None, text: str = SENTENCE) -> RawSegment:
    return RawSegment(start, end, text)


# ---- text ----


def test_clean_removes_direction_marks() -> None:
    assert clean("\u202bהפק נר,  אחד.\u202c") == "הפק נר, אחד."


def test_words_normalise_points_geresh_and_punctuation() -> None:
    assert words("\u202bשָׁלוֹם, ר׳ משה! צה״ל") == ["שלום", "ר", "משה", 'צה"ל']


# ---- window checks ----


def test_speech_counts_overlaps_once_and_stays_in_the_window() -> None:
    turns = [DiarizationTurn(start_ms=5_000, end_ms=15_000, speaker="A"), DiarizationTurn(start_ms=12_000, end_ms=20_000, speaker="B")]
    assert speech_ms(window(), turns) == 10_000
    assert speech_ms(window(source="uncovered"), []) == 20_000


def test_a_clean_window_has_no_problems() -> None:
    segments = [seg(0, 4_000), seg(4_500, 9_000), seg(10_000, None)]
    assert window_problems(window(), segments, 10_000, T) == []


@pytest.mark.parametrize(
    "segments",
    [
        [seg(0, 4_000), seg(None, 9_000), seg(10_000, 12_000)],  # missing time mid-window
        [seg(0, 4_000), seg(3_000, 9_000)],  # going back
        [seg(0, 4_000), seg(5_000, 4_500)],  # ends before it starts
        [seg(0, 21_000)],  # past the window's end
    ],
)
def test_broken_timestamps(segments: list[RawSegment]) -> None:
    assert "timestamps" in window_problems(window(), segments, 10_000, T)


def test_an_empty_speech_window_is_a_problem_but_an_empty_uncovered_one_is_not() -> None:
    assert window_problems(window(), [], 10_000, T) == ["empty"]
    assert window_problems(window(), [seg(0, 1_000, " ... ")], 10_000, T) == ["empty"]
    assert window_problems(window(source="uncovered"), [], 20_000, T) == []


def test_a_loop_is_repetition() -> None:
    # Lesson 13, window 0.
    loop = "אה, " * 25 + "תהיי יישובי טוב."
    assert "repetition" in window_problems(window(), [seg(0, 8_300, loop)], 10_000, T)
    phrase = "אני אומר לך " * 6
    assert "repetition" in window_problems(window(), [seg(0, 8_000, phrase)], 10_000, T)


def test_a_held_character_is_repetition() -> None:
    # Lesson 13, window 77: one "word" over 19 s.
    assert "repetition" in window_problems(window(), [seg(0, 19_000, "א" + "ה" * 200)], 19_000, T)


def test_ordinary_repeats_are_not_repetition() -> None:
    text = "כן כן כן, " + SENTENCE + " 1000000000 שקל"
    assert window_problems(window(), [seg(0, 9_000, text)], 5_000, T) == []


def test_word_rate_outside_the_range_is_marked() -> None:
    assert window_problems(window(), [seg(0, 2_000, "כן")], 20_000, T) == ["word_rate"]  # 0.05 w/s
    many = " ".join(f"מילה{i}" for i in range(140))
    assert window_problems(window(), [seg(0, 19_000, many)], 20_000, T) == ["word_rate"]  # 7 w/s
    # Too little speech to judge.
    assert window_problems(window(), [seg(0, 1_000, "כן")], 2_000, T) == []
    # Few words in an uncovered window are expected (music); too many are not.
    uncovered = window(source="uncovered")
    assert window_problems(uncovered, [seg(0, 2_000, "אין מה קרה")], 20_000, T) == []
    assert window_problems(uncovered, [seg(0, 19_000, many)], 20_000, T) == ["word_rate"]


# ---- placing segments ----


def test_segments_are_offset_by_the_window_filled_and_clamped() -> None:
    placed = place_segments(
        window(),
        [seg(None, 2_000, "א"), seg(3_000, None, "ב"), seg(6_000, None, "ג"), seg(8_000, 25_000, "ד"), seg(9_000, 9_500, "  ")],
    )
    assert placed == [
        (10_000, 12_000, "א"),
        (13_000, 16_000, "ב"),  # open end: the next segment's start
        (16_000, 18_000, "ג"),
        (18_000, 30_000, "ד"),  # clamped to the window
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


def _script(shift_ms: int = 0) -> list[WindowedSegment]:
    texts = [f"{SENTENCE} מספר {i}" for i in range(40)]
    return [
        WindowedSegment(index=i, window=i // 4, start_ms=i * 5_000 + shift_ms, end_ms=i * 5_000 + 4_500 + shift_ms, text=t)
        for i, t in enumerate(texts)
    ]


def _clip_from(script: list[WindowedSegment], at: int) -> list[tuple[int, int, str]]:
    return [(s.start_ms, s.end_ms, s.text) for s in script if s.start_ms >= at and s.end_ms <= at + 12_000]


def test_a_clip_found_where_it_was_taken_matches() -> None:
    script = _script()
    check = match_clip(50_000, _clip_from(script, 50_000), script, T)
    assert check.matched and check.expected_offset_ms == 0 and check.matched_share == 1.0


def test_a_shifted_transcript_fails_the_clip() -> None:
    # Lesson 13's long-form transcript was about 29.5 s early throughout.
    audio_truth = _script()
    stored = _script(shift_ms=-29_500)
    check = match_clip(100_000, _clip_from(audio_truth, 100_000), stored, T)
    assert not check.matched
    assert check.expected_offset_ms == -29_500


def test_a_clip_whose_words_arent_there_fails_without_an_offset() -> None:
    clip = [(50_000, 60_000, "דברים אחרים לגמרי שלא נאמרו בשום מקום בתמלול הזה בכלל")]
    check = match_clip(50_000, clip, _script(), T)
    assert not check.matched and check.expected_offset_ms is None


def test_a_clip_with_too_few_words_proves_nothing() -> None:
    check = match_clip(50_000, [(50_000, 51_000, "כן")], _script(), T)
    assert check.matched and check.expected_offset_ms is None and check.clip_words == 1


# ---- status ----


def test_status() -> None:
    good_clip = ClipCheck(at_ms=0, expected_offset_ms=0, matched=True, clip_words=10, matched_share=1.0)
    far_off = good_clip.model_copy(update={"matched": False, "expected_offset_ms": 4_000})
    not_found = good_clip.model_copy(update={"matched": False, "expected_offset_ms": None})
    resolved = WindowCheck(window=0, problem="empty", retried_with="fb", resolved=True)
    unresolved = WindowCheck(window=1, problem="repetition", retried_with="fb", resolved=False)
    speech = {0: 10_000, 1: 10_000, 2: 80_000}
    assert transcript_status([resolved], [good_clip], speech, T, words_per_min=100) == CheckStatus.PASSED
    assert transcript_status([unresolved], [good_clip], speech, T, words_per_min=100) == CheckStatus.FLAGGED
    # One clip in the wrong place is a wrong time; one not found is a place to listen to.
    assert transcript_status([], [far_off, *[good_clip] * 20], speech, T, words_per_min=100) == CheckStatus.FAILED
    assert transcript_status([], [not_found, *[good_clip] * 4], speech, T, words_per_min=100) == CheckStatus.FLAGGED
    assert transcript_status([], [not_found, not_found, *[good_clip] * 4], speech, T, words_per_min=100) == CheckStatus.FAILED
    strict = T.model_copy(update={"max_unresolved_share": 0.05})
    assert transcript_status([unresolved], [good_clip], speech, strict, words_per_min=100) == CheckStatus.FAILED
    # A silent file (lesson 1847): no words, no clips, nothing marked, and still failed.
    assert transcript_status([], [], {}, T, words_per_min=0) == CheckStatus.FAILED
    lenient = T.model_copy(update={"max_unresolved_share": 0.5})
    assert transcript_status([unresolved], [good_clip], speech, lenient, words_per_min=100) == CheckStatus.FLAGGED


# ---- the whole flow, with a fake model ----

DURATION_MS = 200_000


def position_audio() -> DecodedAudio:
    """Each sample's value is its own position, so a fake transcriber can tell from a
    clip's first sample where in the lesson the clip starts."""
    n = ms_to_samples(DURATION_MS)
    return DecodedAudio(waveform=(torch.arange(n, dtype=torch.float64) / n).to(torch.float32).unsqueeze(0))


class FakeTranscriber:
    """Answers from a script of absolute (start_ms, end_ms, text), relative to each
    clip, the way Whisper reports times. Windows listed in `loops` come back as a loop."""

    def __init__(self, script: list[tuple[int, int, str]], loops: set[int] = set()) -> None:
        self.config = TranscriptionConfig(model_id="fake", beam_size=1)
        self.device = "cpu"
        self.script = script
        self.loops = loops
        self.calls = 0

    def transcribe(self, clips: list[np.ndarray]) -> list[list[RawSegment]]:
        self.calls += 1
        n = ms_to_samples(DURATION_MS)
        out = []
        for c in clips:
            start = round(round(float(c[0]) * n) * 1000 / SAMPLE_RATE)
            end = start + round(len(c) * 1000 / SAMPLE_RATE)
            if start in self.loops:
                out.append([RawSegment(0, 8_000, "אה, " * 30)])
                continue
            out.append(
                [RawSegment(s - start, e - start, t) for s, e, t in self.script if s >= start and e <= end]
            )
        return out


def lesson_script() -> tuple[list[DiarizationTurn], list[tuple[int, int, str]]]:
    turns, script = [], []
    for i in range(36):
        s = 1_000 + i * 5_400
        turns.append(DiarizationTurn(start_ms=s, end_ms=s + 5_000, speaker="AB"[i // 6 % 2]))
        script.append((s + 200, s + 4_800, f"{SENTENCE} מספר {i}"))
    return turns, script


def test_transcribe_lesson_puts_every_segment_at_its_true_time() -> None:
    turns, script = lesson_script()
    fallback = FakeTranscriber(script)
    transcript = transcribe_lesson(
        position_audio(),
        turns,
        config_name="primary",
        transcriber=FakeTranscriber(script),  # type: ignore[arg-type]
        fallback_name="fb",
        fallback=lambda: fallback,  # type: ignore[arg-type, return-value]
        thresholds=T,
        seed=7,
    )
    assert [(s.start_ms, s.end_ms, s.text) for s in transcript.segments] == script
    assert [s.index for s in transcript.segments] == list(range(len(script)))
    assert transcript.window_checks == []
    assert len(transcript.clip_checks) == 2  # 200 s
    assert all(c.matched and c.expected_offset_ms is not None and abs(c.expected_offset_ms) < 500 for c in transcript.clip_checks)
    assert fallback.calls == 0  # never loaded


def test_a_looping_window_is_retried_with_the_fallback_and_replaced() -> None:
    turns, script = lesson_script()
    primary = FakeTranscriber(script)
    first = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=primary,  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: primary, thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    looping = first.windows[2].start_ms
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p",
        transcriber=FakeTranscriber(script, loops={looping}),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(script),  # type: ignore[arg-type, return-value]
        thresholds=T, seed=7,
    )
    assert transcript.window_checks == [WindowCheck(window=2, problem="repetition", retried_with="fb", resolved=True)]
    assert [(s.start_ms, s.end_ms, s.text) for s in transcript.segments] == script


def test_a_window_the_fallback_cant_fix_stays_marked() -> None:
    turns, script = lesson_script()
    first_window = 1_000 - 200
    loops = {first_window}
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p",
        transcriber=FakeTranscriber(script, loops=loops),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(script, loops=loops),  # type: ignore[arg-type, return-value]
        thresholds=T, seed=7,
    )
    # The speech the loop stood in for, past its 8 s, is filled as a gap; the loop stays.
    assert transcript.window_checks == [
        WindowCheck(window=0, problem="gap", retried_with="fb", resolved=True),
        WindowCheck(window=0, problem="repetition", retried_with="fb", resolved=False),
    ]
    # Kept, marked, not dropped.
    assert transcript.segments[0].text.startswith("אה,")


def test_a_silent_lesson_fails() -> None:
    from data_pipelines.processing.postprocess import status_of

    silence = DecodedAudio(waveform=torch.zeros(1, ms_to_samples(120_000)))
    transcript = transcribe_lesson(
        silence, [], config_name="p", transcriber=FakeTranscriber([]),  # type: ignore[arg-type]
        fallback_name="p", fallback=lambda: FakeTranscriber([]), thresholds=T, seed=1,  # type: ignore[arg-type, return-value]
    )
    assert transcript.windows == [] and transcript.segments == [] and transcript.clip_checks == []
    assert status_of(transcript, [], T) == CheckStatus.FAILED


# ---- too few words, and gaps ----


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
    assert speech_gaps([_turn(0, 30_000)], [], T) == [(0, 25_000), (25_000, 30_000)]


def test_text_already_beside_a_gap_is_known() -> None:
    assert is_known("כן, בבקשה", ["כן, בבקשה."], T)
    assert not is_known("נכנסתי לשלג ונכנס שלג לתוך הנעל", ["שלום וברכה בבקשה כבודו"], T)


def test_a_window_with_too_few_words_is_retried() -> None:
    turns, script = lesson_script()
    # The primary skips the first window but for one word.
    lost = [(1_200, 1_900, "שלום")] + [s for s in script if s[0] > 22_000]
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=FakeTranscriber(lost),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(script), thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    assert WindowCheck(window=0, problem="word_rate", retried_with="fb", resolved=True) in transcript.window_checks
    assert [(s.start_ms, s.end_ms, s.text) for s in transcript.segments] == script


def test_a_skipped_stretch_is_filled_in_place() -> None:
    turns, script = lesson_script()
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=FakeTranscriber(script[:10] + script[11:]),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(script), thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    # Its text differs from its neighbours' by one number, so it counts as known: resolved, not repeated.
    assert [c.problem for c in transcript.window_checks] == ["gap"] and transcript.window_checks[0].resolved
    assert len(transcript.segments) == len(script) - 1

    new = [*script[:10], (script[10][0], script[10][1], "נכנסתי לשלג ונכנס שלג לתוך הנעל"), *script[11:]]
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=FakeTranscriber(script[:10] + script[11:]),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(new), thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    assert [(s.start_ms, s.end_ms, s.text) for s in transcript.segments] == new
    assert [s.index for s in transcript.segments if s.filled] == [10]
    assert [s.index for s in transcript.segments] == list(range(len(new)))


def test_a_gap_with_nothing_in_it_stays_marked() -> None:
    turns, script = lesson_script()
    lost = script[:10] + script[11:]
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=FakeTranscriber(lost),  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: FakeTranscriber(lost), thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    assert [(c.problem, c.resolved) for c in transcript.window_checks] == [("gap", False)]


def test_a_loop_where_nobody_speaks_is_marked_no_speech_and_does_not_flag() -> None:
    from data_pipelines.processing.postprocess import status_of

    # Loud audio throughout, and nobody diarized in the first 20 s: an uncovered window.
    turns, script = lesson_script()
    audio = DecodedAudio(waveform=position_audio().waveform * 0.5 + 0.4)

    class Jingle(FakeTranscriber):
        def transcribe(self, clips: list[np.ndarray]) -> list[list[RawSegment]]:
            out = super().transcribe([(c - 0.4) / 0.5 for c in clips])
            return [[RawSegment(0, 5_000, "א" + "ה" * 60)] if not o else o for o in out]

    late = [t for t in turns if t.start_ms > 20_000]
    model = Jingle([s for s in script if s[0] > 20_000])
    transcript = transcribe_lesson(
        audio, late, config_name="p", transcriber=model,  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: model, thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    marked = {s.window for s in transcript.segments if s.no_speech}
    assert marked and all(transcript.windows[w].source == "uncovered" for w in marked)
    assert {c.window for c in transcript.window_checks if not c.resolved} == marked
    assert not any(s.no_speech for s in transcript.segments if s.start_ms > 22_000)
    assert status_of(transcript, late, T) == CheckStatus.PASSED

    # The same loop where someone was diarized is lost speech: marked as a fault.
    loop = FakeTranscriber(script, loops={800})
    transcript = transcribe_lesson(
        position_audio(), turns, config_name="p", transcriber=loop,  # type: ignore[arg-type]
        fallback_name="fb", fallback=lambda: loop, thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
    )
    assert not any(s.no_speech for s in transcript.segments)
    # Without its clips: one of them falls inside the loop.
    assert status_of(transcript.model_copy(update={"clip_checks": []}), turns, T) == CheckStatus.FLAGGED


def test_a_bad_clip_gets_another_attempt() -> None:
    """Lesson 1852: the transcript was right, and the clip's own transcription wasn't."""
    from data_pipelines.processing.postprocess import status_of

    turns, script = lesson_script()

    class BadAtClips(FakeTranscriber):
        def transcribe(self, clips: list[np.ndarray]) -> list[list[RawSegment]]:
            is_clip = [len(c) == ms_to_samples(T.clip_ms) for c in clips]
            garbled = [RawSegment(0, 12_000, "איך אתה שומע אותי עכשיו טוב מאוד חבר")]
            return [garbled if bad else out for bad, out in zip(is_clip, super().transcribe(clips))]

    def run(fallback: FakeTranscriber) -> CheckStatus:
        transcript = transcribe_lesson(
            position_audio(), turns, config_name="p", transcriber=BadAtClips(script),  # type: ignore[arg-type]
            fallback_name="fb", fallback=lambda: fallback, thresholds=T, seed=7,  # type: ignore[arg-type, return-value]
        )
        return status_of(transcript, turns, T)

    assert run(FakeTranscriber(script)) == CheckStatus.PASSED
    assert run(BadAtClips(script)) == CheckStatus.FAILED  # none of them found
