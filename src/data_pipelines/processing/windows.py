"""Diarization turns → transcription windows (documents/pipelines/audio.md).

Whisper is given one window at a time, each under its 30 s input, cut only where nobody
is speaking. Long-form transcription drifted 25–30 s on lesson 13; a window can only be
wrong inside itself, and its segment times are offset by the window's own start.

Pure: the turns, the lesson's frame energies and its decoded length in, windows out.
"""

from collections import deque
from dataclasses import dataclass
from typing import Literal, Self

import numpy as np
from pydantic import BaseModel, model_validator

from data_pipelines.processing.frames import FrameEnergies
from data_pipelines.processing.turns import DiarizationTurn

# Whisper's input length. A padded window must fit in it.
WHISPER_INPUT_MS = 30_000


class WindowingParams(BaseModel):
    # Longest window before padding.
    max_window_ms: int = 25_000
    # Added on both sides of a window, never into a neighbour or past the audio's ends.
    pad_ms: int = 200
    # Turns closer than this, whoever speaks, form one speech region; a window is only
    # ever cut at a gap of at least this length (or inside a too-long region).
    merge_gap_ms: int = 300
    # When a window is full, a gap at a speaker change is preferred over the last gap,
    # if it ends a region no further than this before the limit.
    speaker_change_search_ms: int = 5_000
    # A region longer than the limit is cut at its quietest frame in this span before
    # the limit.
    split_search_ms: int = 5_000
    # Gaps between windows longer than this are searched for speech diarization missed.
    uncovered_min_gap_ms: int = 5_000
    # A frame counts as speech if it is no more than this far below the median level of
    # the lesson's diarized speech.
    uncovered_margin_db: float = 15.0
    # And never if it is quieter than this, whatever the lesson's level: on a silent file
    # (lesson 1847) the "speech level" is silence itself.
    uncovered_floor_db: float = -60.0
    # Speech frames separated by less than this are one stretch of missed speech.
    uncovered_join_ms: int = 1_000
    # A stretch with less speech than this is ignored (a click, a cough, a jingle hit).
    uncovered_min_speech_ms: int = 500

    @model_validator(mode="after")
    def _fits_whisper(self) -> Self:
        if self.max_window_ms + 2 * self.pad_ms > WHISPER_INPUT_MS:
            raise ValueError(
                f"max_window_ms + 2 * pad_ms = {self.max_window_ms + 2 * self.pad_ms} ms, "
                f"over Whisper's {WHISPER_INPUT_MS} ms input"
            )
        if self.speaker_change_search_ms > self.max_window_ms or self.split_search_ms > self.max_window_ms:
            raise ValueError("search spans must be shorter than max_window_ms")
        return self


class Window(BaseModel):
    index: int
    # The padded range that is transcribed. Segment times are offset by start_ms.
    start_ms: int
    end_ms: int
    source: Literal["diarization", "uncovered"]
    # Diarization labels inside the window, in order of first appearance.
    speakers: list[str]


@dataclass(frozen=True)
class _Region:
    """Speech, from merged turns; or a piece of one after a split."""

    start_ms: int
    end_ms: int
    turns: tuple[DiarizationTurn, ...]

    @property
    def length_ms(self) -> int:
        return self.end_ms - self.start_ms

    def first_speaker(self) -> str | None:
        return min(self.turns, key=lambda t: t.start_ms).speaker if self.turns else None

    def last_speaker(self) -> str | None:
        return max(self.turns, key=lambda t: t.end_ms).speaker if self.turns else None


@dataclass(frozen=True)
class _Span:
    """A window before padding."""

    start_ms: int
    end_ms: int
    source: Literal["diarization", "uncovered"]
    turns: tuple[DiarizationTurn, ...]


def make_windows(
    turns: list[DiarizationTurn],
    energies: FrameEnergies,
    duration_ms: int,
    params: WindowingParams,
) -> list[Window]:
    regions = _regions(turns, duration_ms, params.merge_gap_ms)
    spans = [_Span(r.start_ms, r.end_ms, "diarization", r.turns) for r in _pack(regions, energies, params)]
    threshold_db = max(_speech_level(energies, regions) - params.uncovered_margin_db, params.uncovered_floor_db)
    uncovered = [
        _Span(r.start_ms, r.end_ms, "uncovered", ())
        for gap_start, gap_end in _gaps(spans, duration_ms)
        if gap_end - gap_start > params.uncovered_min_gap_ms
        for r in _pack(_missed_speech(gap_start, gap_end, energies, threshold_db, params), energies, params)
    ]
    return _pad(sorted(spans + uncovered, key=lambda s: s.start_ms), duration_ms, params.pad_ms)


def _regions(turns: list[DiarizationTurn], duration_ms: int, merge_gap_ms: int) -> list[_Region]:
    clamped = sorted(
        (
            t.model_copy(update={"start_ms": max(0, t.start_ms), "end_ms": min(duration_ms, t.end_ms)})
            for t in turns
        ),
        key=lambda t: (t.start_ms, t.end_ms),
    )
    regions: list[_Region] = []
    for turn in clamped:
        if turn.end_ms <= turn.start_ms:
            continue
        if regions and turn.start_ms - regions[-1].end_ms < merge_gap_ms:
            last = regions[-1]
            regions[-1] = _Region(last.start_ms, max(last.end_ms, turn.end_ms), (*last.turns, turn))
        else:
            regions.append(_Region(turn.start_ms, turn.end_ms, (turn,)))
    return regions


def _pack(regions: list[_Region], energies: FrameEnergies, params: WindowingParams) -> list[_Region]:
    """Consecutive regions → windows (as regions) of at most max_window_ms, cut at gaps.

    A region too long for any window starts its own and is split at its quietest frame
    near the limit; the remainder goes on like any other region.
    """
    limit = params.max_window_ms
    pending = deque(regions)
    windows: list[_Region] = []
    current: list[_Region] = []

    def emit(parts: list[_Region]) -> None:
        windows.append(
            _Region(parts[0].start_ms, parts[-1].end_ms, tuple(t for p in parts for t in p.turns))
        )

    while pending:
        region = pending.popleft()
        if not current:
            if region.length_ms > limit:
                cut = _quietest_cut(region.start_ms + limit, params.split_search_ms, energies)
                emit([_slice(region, region.start_ms, cut)])
                pending.appendleft(_slice(region, cut, region.end_ms))
            else:
                current = [region]
            continue
        if region.end_ms - current[0].start_ms <= limit:
            current.append(region)
            continue
        # Full. Cut after current[k]: by default the last gap, but a speaker change no
        # further than speaker_change_search_ms before the limit wins.
        following = [*current[1:], region]
        earliest = current[0].start_ms + limit - params.speaker_change_search_ms
        k = next(
            (
                i
                for i in range(len(current) - 1, -1, -1)
                if current[i].end_ms >= earliest
                and _is_speaker_change(current[i], following[i])
            ),
            len(current) - 1,
        )
        emit(current[: k + 1])
        pending.extendleft(reversed([*current[k + 1 :], region]))
        current = []
    if current:
        emit(current)
    return windows


def _is_speaker_change(before: _Region, after: _Region) -> bool:
    a, b = before.last_speaker(), after.first_speaker()
    return a is not None and b is not None and a != b


def _slice(region: _Region, start_ms: int, end_ms: int) -> _Region:
    turns = tuple(t for t in region.turns if t.start_ms < end_ms and t.end_ms > start_ms)
    return _Region(start_ms, end_ms, turns)


def _quietest_cut(limit_ms: int, search_ms: int, energies: FrameEnergies) -> int:
    """The middle of the quietest whole frame in [limit - search, limit]; the latest of
    equals, to fill the window. The limit itself if no frame is measured there."""
    frame = energies.frame_ms
    first = -(-(limit_ms - search_ms) // frame)  # ceiling: whole frames only
    last = min(limit_ms // frame, len(energies))  # exclusive
    if last <= first:
        return limit_ms
    levels = energies.db[first:last]
    quietest = first + len(levels) - 1 - int(np.argmin(levels[::-1]))
    return quietest * frame + frame // 2


def _gaps(spans: list[_Span], duration_ms: int) -> list[tuple[int, int]]:
    edges = [0, *(edge for s in spans for edge in (s.start_ms, s.end_ms)), duration_ms]
    return [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]


def _missed_speech(
    gap_start: int,
    gap_end: int,
    energies: FrameEnergies,
    threshold_db: float,
    params: WindowingParams,
) -> list[_Region]:
    """Stretches of speech-level audio inside a gap. An energy test only: music at speech
    level counts too, and costs a window that transcribes to nothing."""
    frame = energies.frame_ms
    first = -(-gap_start // frame)
    last = min(gap_end // frame, len(energies))
    loud = [i for i in range(first, last) if energies.db[i] >= threshold_db]

    stretches: list[list[int]] = []
    for i in loud:
        if stretches and (i - stretches[-1][-1] - 1) * frame < params.uncovered_join_ms:
            stretches[-1].append(i)
        else:
            stretches.append([i])
    return [
        _Region(s[0] * frame, (s[-1] + 1) * frame, ())
        for s in stretches
        if len(s) * frame >= params.uncovered_min_speech_ms
    ]


def _speech_level(energies: FrameEnergies, regions: list[_Region]) -> float:
    """Median level of the frames inside diarized speech: the lesson's own speech level,
    so a quiet recording isn't judged by a loud one's standard. With no diarized speech,
    the 90th percentile of the whole lesson."""
    frame = energies.frame_ms
    inside = [
        energies.db[i]
        for r in regions
        for i in range(r.start_ms // frame, min(-(-r.end_ms // frame), len(energies)))
    ]
    if inside:
        return float(np.median(inside))
    return float(np.percentile(energies.db, 90)) if len(energies) else 0.0


def _pad(spans: list[_Span], duration_ms: int, pad_ms: int) -> list[Window]:
    """Pad each side by pad_ms, or by half the gap to a neighbour if that is less, so
    padded windows never overlap."""
    windows = []
    for i, span in enumerate(spans):
        room_before = span.start_ms - spans[i - 1].end_ms if i else 2 * span.start_ms
        room_after = spans[i + 1].start_ms - span.end_ms if i + 1 < len(spans) else 2 * (duration_ms - span.end_ms)
        windows.append(
            Window(
                index=i,
                start_ms=span.start_ms - min(pad_ms, room_before // 2),
                end_ms=span.end_ms + min(pad_ms, room_after // 2),
                source=span.source,
                speakers=_speakers(span),
            )
        )
    return windows


def _speakers(span: _Span) -> list[str]:
    ordered = sorted(span.turns, key=lambda t: max(t.start_ms, span.start_ms))
    return list(dict.fromkeys(t.speaker for t in ordered))
