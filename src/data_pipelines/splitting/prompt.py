"""What a model is sent for a window (plan §2, §3)."""

import hashlib
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from data_pipelines.config import REPO_ROOT
from data_pipelines.processing.transcript import TimedText
from data_pipelines.processing.text import clean
from data_pipelines.splitting.programs import Program
from data_pipelines.splitting.settings import Form
from data_pipelines.splitting.text import LessonText, Line
from data_pipelines.splitting.windows import Window

INSTRUCTIONS = REPO_ROOT / "evaluation" / "qa" / "splitting" / "instructions.md"


class Transcripts(BaseModel):
    """Each transcription as it was, for Form.FULL."""

    main: list[TimedText]
    second: list[TimedText]


def clock(ms: int) -> str:
    return f"{ms // 60_000}:{ms // 1000 % 60:02d}"


def write_lines(lines: Sequence[Line], differences: bool = True) -> str:
    written = []
    for line in lines:
        mark = " (2)" if line.from_second else ""
        written.append(f"{line.number} [{clock(line.start_ms)}] {line.speaker or '-'}{mark}: {line.text}")
        if differences and line.other is not None:
            written.append(f"   ~ {line.other or '(nothing)'}")
    return "\n".join(written)


def _in_full(segments: Sequence[TimedText], lines: Sequence[Line]) -> str:
    start, end = lines[0].start_ms, lines[-1].end_ms
    return "\n".join(f"[{clock(s.start_ms)}] {clean(s.text)}" for s in segments if s.end_ms > start and s.start_ms < end)


def instructions_id() -> str:
    """Stands for the instructions' exact text, so runs with different ones aren't mixed."""
    return hashlib.sha256(INSTRUCTIONS.read_bytes()).hexdigest()[:8]


def system_prompt(program: Program) -> str:
    return f"{INSTRUCTIONS.read_text(encoding='utf-8').strip()}\n\n## The program\n\n{program.description.strip()}\n"


def user_prompt(text: LessonText, window: Window, form: Form, transcripts: Transcripts | None) -> str:
    lines = [line for line in text.lines if window.first <= line.number <= window.last]
    written = f"Lines {window.first} to {window.last} of {len(text.lines)}:\n\n{write_lines(lines, form == Form.DIFFERENCES)}"
    if form == Form.FULL:
        if transcripts is None:
            raise ValueError("the full form needs both transcriptions")
        written += (
            "\n\nThe same stretch as each speech recognition wrote it, to read beside the numbered lines."
            f"\n\nFirst:\n\n{_in_full(transcripts.main, lines)}\n\nSecond:\n\n{_in_full(transcripts.second, lines)}"
        )
    return written
