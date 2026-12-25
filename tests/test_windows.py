"""Turns → windows (m1-transcripts-plan.md §5.3)."""

import random

from collections.abc import Sequence

import numpy as np
import pytest
from pydantic import ValidationError

from data_pipelines.processing.frames import FrameEnergies
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import WindowingParams, make_windows

FRAME = 100
SPEECH_DB = -20.0
SILENCE_DB = -80.0


def turn(start_s: float, end_s: float, speaker: str = "A") -> DiarizationTurn:
    return DiarizationTurn(start_ms=round(start_s * 1000), end_ms=round(end_s * 1000), speaker=speaker)


def energies_for(duration_ms: int, turns: list[DiarizationTurn], extra_speech: Sequence[tuple[int, int]] = ()) -> FrameEnergies:
    """Speech level inside turns and the extra ranges, silence elsewhere."""
    db = np.full(-(-duration_ms // FRAME), SILENCE_DB)
    for start, end in [(t.start_ms, t.end_ms) for t in turns] + list(extra_speech):
        start, end = max(0, start), min(duration_ms, end)
        db[start // FRAME : -(-end // FRAME)] = SPEECH_DB
    return FrameEnergies(frame_ms=FRAME, db=db)


def windows_for(turns, duration_ms, params=WindowingParams(), extra_speech=()):
    return make_windows(turns, energies_for(duration_ms, turns, extra_speech), duration_ms, params)


def spans(windows):
    return [(w.start_ms, w.end_ms) for w in windows]


def test_one_short_turn_is_one_padded_window() -> None:
    windows = windows_for([turn(1, 5)], 10_000)
    assert spans(windows) == [(800, 5_200)]
    assert windows[0].source == "diarization"
    assert windows[0].speakers == ["A"]
    assert windows[0].index == 0


def test_padding_stops_at_the_audio_ends() -> None:
    assert spans(windows_for([turn(0.05, 9.95)], 10_000)) == [(0, 10_000)]


def test_turns_closer_than_the_merge_gap_are_one_region() -> None:
    # 1 s turns 200 ms apart: one region of 27.4 s, longer than a window. It is split
    # inside, at the latest of its quietest frames before 25 s: a 200 ms pause at 23.8 s.
    turns = [turn(i * 1.2, i * 1.2 + 1) for i in range(23)]
    assert spans(windows_for(turns, 30_000)) == [(0, 23_950), (23_950, 27_600)]


def test_regions_are_packed_up_to_the_limit_and_cut_at_gaps() -> None:
    # 4 s of speech every 5 s: five fit in a window (24 s), the sixth doesn't.
    turns = [turn(i * 5, i * 5 + 4) for i in range(12)]
    windows = windows_for(turns, 60_000)
    assert spans(windows) == [(0, 24_200), (24_800, 49_200), (49_800, 59_200)]


def test_a_gap_at_a_speaker_change_near_the_limit_is_preferred() -> None:
    # A A A A B B..., 4 s turns every 5 s. The last gap that fits follows the 5th turn
    # (B to B). The A→B change follows the 4th, which ends at 19 s: 6 s before the
    # limit, so it is preferred with a 6 s search span and not with the default 5 s.
    speakers = "AAAABBBBBB"
    turns = [turn(i * 5, i * 5 + 4, s) for i, s in enumerate(speakers)]
    assert windows_for(turns, 50_000)[0].end_ms == 24_200
    params = WindowingParams(speaker_change_search_ms=6_000)
    windows = windows_for(turns, 50_000, params)
    assert windows[0].end_ms == 19_200
    assert windows[0].speakers == ["A"]
    assert windows[1].speakers == ["B"]


def test_a_speaker_change_too_far_back_is_not_preferred() -> None:
    speakers = "AABBBBBBBB"
    turns = [turn(i * 5, i * 5 + 4, s) for i, s in enumerate(speakers)]
    windows = windows_for(turns, 50_000)
    # The change ends at 9 s, 16 s before the limit: the window is filled instead.
    assert windows[0].end_ms == 24_200
    assert windows[0].speakers == ["A", "B"]


def test_a_long_region_is_cut_at_its_quietest_frame_near_the_limit() -> None:
    turns = [turn(0, 60)]
    energies = energies_for(60_000, turns)
    energies.db[221] = -50.0  # 22.1–22.2 s, inside the last 5 s before 25 s
    energies.db[150] = -70.0  # quieter, but 10 s before the limit: not considered
    windows = make_windows(turns, energies, 60_000, WindowingParams())
    assert windows[0].start_ms == 0
    assert windows[0].end_ms == 22_150
    # The pieces abut: no padding into each other.
    assert windows[1].start_ms == 22_150
    assert all(w.end_ms - w.start_ms <= 25_000 for w in windows)
    assert windows[-1].end_ms == 60_000


def test_a_long_region_without_a_quiet_frame_is_cut_as_late_as_possible() -> None:
    windows = windows_for([turn(0, 60)], 60_000)
    assert windows[0].end_ms == 24_950
    assert windows[1].start_ms == 24_950


def test_after_a_split_the_rest_of_a_long_region_packs_with_what_follows() -> None:
    # 30 s region, then a short turn: the remainder (5 s) and the short turn share a window.
    windows = windows_for([turn(0, 30), turn(31, 33)], 40_000)
    assert len(windows) == 2
    assert windows[1].end_ms == 33_200


def test_padding_shares_a_short_gap_between_neighbours() -> None:
    # Regions 300 ms apart (a cut is allowed at exactly merge_gap_ms), forced apart by
    # the window limit: each side gets 150 ms.
    turns = [turn(0, 20), turn(20.3, 30)]
    windows = windows_for(turns, 40_000)
    assert spans(windows) == [(0, 20_150), (20_150, 30_200)]


def test_overlapping_speakers_are_one_region_listed_in_order() -> None:
    windows = windows_for([turn(1, 5, "B"), turn(4, 8, "A"), turn(7.9, 9, "B")], 20_000)
    assert len(windows) == 1
    assert windows[0].speakers == ["B", "A"]


def test_turns_outside_the_audio_are_clamped() -> None:
    windows = windows_for([turn(-1, 3), turn(38, 45)], 40_000)
    assert spans(windows) == [(0, 3_200), (37_800, 40_000)]


def test_speech_diarization_missed_in_a_long_gap_gets_its_own_window() -> None:
    # The opening greeting of lesson 2213: speech at 2–4 s, diarization starts at 10 s.
    turns = [turn(10, 20)]
    windows = windows_for(turns, 30_000, extra_speech=[(2_000, 4_000)])
    assert [(w.start_ms, w.end_ms, w.source) for w in windows] == [
        (1_800, 4_200, "uncovered"),
        (9_800, 20_200, "diarization"),
    ]
    assert windows[0].speakers == []
    assert [w.index for w in windows] == [0, 1]


def test_quiet_noise_and_clicks_and_short_gaps_are_not_uncovered_speech() -> None:
    turns = [turn(10, 20), turn(24, 36)]  # two windows, 4 s apart
    energies = energies_for(40_000, turns)
    energies.db[20:40] = SPEECH_DB - 30  # 2–4 s, well below speech level
    energies.db[60:62] = SPEECH_DB  # 6.0–6.2 s, a 200 ms click
    energies.db[215:225] = SPEECH_DB  # inside a 4 s gap, too short a gap to search
    windows = make_windows(turns, energies, 40_000, WindowingParams())
    assert all(w.source == "diarization" for w in windows)


def test_speech_separated_by_short_pauses_is_one_uncovered_stretch() -> None:
    turns = [turn(20, 25)]
    windows = windows_for(turns, 30_000, extra_speech=[(2_000, 3_000), (3_500, 5_000)])
    assert (windows[0].start_ms, windows[0].end_ms, windows[0].source) == (1_800, 5_200, "uncovered")


def test_no_turns_at_all_is_all_uncovered() -> None:
    windows = windows_for([], 60_000, extra_speech=[(1_000, 50_000)])
    assert windows and all(w.source == "uncovered" for w in windows)
    assert windows[0].start_ms == 800
    assert all(w.end_ms - w.start_ms <= 25_400 for w in windows)


def test_digital_silence_gets_no_windows() -> None:
    energies = FrameEnergies(frame_ms=FRAME, db=np.full(600, -120.0))
    assert make_windows([], energies, 60_000, WindowingParams()) == []


def test_window_params_must_fit_whisper() -> None:
    with pytest.raises(ValidationError):
        WindowingParams(max_window_ms=29_800, pad_ms=200)


@pytest.mark.parametrize("seed", range(30))
def test_invariants_on_random_turns(seed: int) -> None:
    rng = random.Random(seed)
    duration = 600_000
    turns, t = [], 0
    while t < duration - 1_000:
        t += rng.choice([0, 100, 250, 400, 1_500, 7_000])
        length = rng.choice([300, 2_000, 8_000, 30_000, 70_000])
        turns.append(DiarizationTurn(start_ms=t, end_ms=min(duration, t + length), speaker=rng.choice("ABC")))
        t += length - rng.choice([0, 0, 500])  # some overlap
    params = WindowingParams()
    windows = windows_for(turns, duration, params)

    assert [w.index for w in windows] == list(range(len(windows)))
    for a, b in zip(windows, windows[1:]):
        assert a.end_ms <= b.start_ms
    for w in windows:
        assert 0 <= w.start_ms < w.end_ms <= duration
        assert w.end_ms - w.start_ms <= params.max_window_ms + 2 * params.pad_ms
    # Every moment of diarized speech is in some window.
    covered = np.zeros(duration, dtype=bool)
    for w in windows:
        covered[w.start_ms : w.end_ms] = True
    for tr in turns:
        assert covered[tr.start_ms : tr.end_ms].all()
