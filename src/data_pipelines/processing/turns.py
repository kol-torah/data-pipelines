"""Diarization turns, the shape shared by diarization, windowing and (from step 7) the
speaker-assignment rule. Its own module so windowing doesn't import pyannote."""

from bisect import bisect_left

from pydantic import BaseModel


class DiarizationTurn(BaseModel):
    start_ms: int
    end_ms: int
    speaker: str


def dominant_speaker(start_ms: int, end_ms: int, turns: list[DiarizationTurn], ends: list[int]) -> str | None:
    """The speaker with the most time inside [start_ms, end_ms), or None if no turn
    overlaps it. `turns` sorted by start; `ends` is the running maximum of their ends
    (so a long turn that began early is still found)."""
    time: dict[str, int] = {}
    for turn in turns[bisect_left(ends, start_ms + 1):]:
        if turn.start_ms >= end_ms:
            break
        overlap = min(end_ms, turn.end_ms) - max(start_ms, turn.start_ms)
        if overlap > 0:
            time[turn.speaker] = time.get(turn.speaker, 0) + overlap
    return max(time, key=lambda speaker: time[speaker]) if time else None


def running_ends(turns: list[DiarizationTurn]) -> list[int]:
    ends, latest = [], 0
    for turn in turns:
        latest = max(latest, turn.end_ms)
        ends.append(latest)
    return ends
