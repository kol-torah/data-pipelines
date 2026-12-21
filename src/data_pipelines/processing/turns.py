"""Diarization turns, the shape shared by diarization, windowing and (from step 7) the
speaker-assignment rule. Its own module so windowing doesn't import pyannote."""

from pydantic import BaseModel


class DiarizationTurn(BaseModel):
    start_ms: int
    end_ms: int
    speaker: str
