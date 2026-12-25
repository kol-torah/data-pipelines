"""What an audio run is doing: for the terminal's bars, and for whoever isn't watching it.

A run writes its state to RUN_STATE_PATH as it goes. The admin app reads it
(routers/pipeline.py), together with whether the run's advisory lock is still held, so a
run that died without finishing shows as interrupted rather than running forever.

One file, overwritten: it describes the latest run only. The record of what was done is
the database (stage_runs, diarizations, transcriptions), not this.
"""

import os
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from data_pipelines.config import REPO_ROOT
from data_pipelines.pipelines.audio.state import LessonWork

RUN_STATE_PATH = REPO_ROOT / "data" / "run-state" / "audio.json"
RECENT = 10
# A step reports many times a second; the file needn't follow all of it.
WRITE_EVERY_S = 1.0


class RunStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    # Stopped after repeated failures.
    ABORTED = "aborted"
    # Ctrl-C, or an error outside any one lesson.
    STOPPED = "stopped"


class CurrentLesson(BaseModel):
    lesson_id: int
    series_slug: str
    duration_s: float
    started_at: datetime
    steps_total: int
    steps_done: int = 0
    # "diarize: embeddings", "transcribe: turbo_greedy". None between steps.
    step: str | None = None
    step_done: int = 0
    step_total: int = 0


class FinishedLesson(BaseModel):
    lesson_id: int
    series_slug: str
    ok: bool
    elapsed_s: float
    duration_s: float
    # What came of it: speakers and missed speech, or the error.
    note: str


class RunState(BaseModel):
    pid: int
    # The command line's selection, for display ("--series r-eliyaho-q-a").
    selection: str
    started_at: datetime
    updated_at: datetime
    ended_at: datetime | None = None
    status: RunStatus = RunStatus.RUNNING
    error: str | None = None
    lessons_total: int = 0
    lessons_done: int = 0
    lessons_failed: int = 0
    audio_total_s: float = 0.0
    audio_done_s: float = 0.0
    # At the speed each step has had in this run; None until every step has been timed.
    remaining_s: float | None = None
    current: CurrentLesson | None = None
    # Newest first.
    recent: list[FinishedLesson] = []


def now() -> datetime:
    return datetime.now(UTC)


def read_run_state(path: Path | None = None) -> RunState | None:
    try:
        return RunState.model_validate_json((path or RUN_STATE_PATH).read_text())
    except FileNotFoundError:
        return None


def step_names(work: LessonWork) -> list[str]:
    return [*(["diarize"] if work.diarize else []), *(f"transcribe: {name}" for name in work.transcribe)]


class RunTracker:
    """Keeps RUN_STATE_PATH current. Every change is written whole, under a temporary
    name and renamed, so a reader never sees half a file. With path None it only keeps
    count (tests)."""

    def __init__(self, selection: str, path: Path | None = RUN_STATE_PATH) -> None:
        self.path = path
        started = now()
        self.state = RunState(pid=os.getpid(), selection=selection, started_at=started, updated_at=started)
        # Audio seconds each step still has to do, and has done in how long.
        self._to_do: dict[str, float] = defaultdict(float)
        self._did: dict[str, tuple[float, float]] = {}
        self._lesson_steps: list[str] = []
        self._written = 0.0
        self._write()

    def plan(self, work: Sequence[LessonWork]) -> None:
        self.state.lessons_total = len(work)
        self.state.audio_total_s = sum(w.job.duration_s for w in work)
        for w in work:
            for step in step_names(w):
                self._to_do[step] += w.job.duration_s
        self._write()

    def start_lesson(self, work: LessonWork) -> None:
        self._lesson_steps = step_names(work)
        self.state.current = CurrentLesson(
            lesson_id=work.job.lesson_id,
            series_slug=work.job.series_slug,
            duration_s=work.job.duration_s,
            started_at=now(),
            steps_total=len(self._lesson_steps),
        )
        self._write()

    def step(self, label: str, done: int, total: int) -> None:
        current = self.state.current
        assert current is not None
        current.step, current.step_done, current.step_total = label, done, total
        if time.monotonic() - self._written > WRITE_EVERY_S:
            self._write()

    def finish_step(self, step: str, elapsed_s: float) -> None:
        current = self.state.current
        assert current is not None
        current.steps_done += 1
        current.step = None
        audio, elapsed = self._did.get(step, (0.0, 0.0))
        self._did[step] = (audio + current.duration_s, elapsed + elapsed_s)
        self._give_up(step)
        self._write()

    def finish_lesson(self, *, ok: bool, note: str) -> None:
        current = self.state.current
        assert current is not None
        if ok:
            self.state.lessons_done += 1
        else:
            self.state.lessons_failed += 1
        self.state.audio_done_s += current.duration_s
        # Steps a failure left undone won't be done in this run.
        for step in list(self._lesson_steps):
            self._give_up(step)
        finished = FinishedLesson(
            lesson_id=current.lesson_id,
            series_slug=current.series_slug,
            ok=ok,
            elapsed_s=(now() - current.started_at).total_seconds(),
            duration_s=current.duration_s,
            note=note,
        )
        self.state.recent = [finished, *self.state.recent][:RECENT]
        self.state.current = None
        self._write()

    def finish(self, status: RunStatus, error: str | None = None) -> None:
        self.state.status = status
        self.state.error = error
        self.state.ended_at = now()
        self.state.current = None
        self._write()

    def _give_up(self, step: str) -> None:
        assert self.state.current is not None
        self._lesson_steps.remove(step)
        self._to_do[step] -= self.state.current.duration_s
        waiting = {s: audio for s, audio in self._to_do.items() if audio > 0.5}
        if all(s in self._did for s in waiting):
            self.state.remaining_s = sum(audio * self._did[s][1] / self._did[s][0] for s, audio in waiting.items())

    def _write(self) -> None:
        self.state.updated_at = now()
        self._written = time.monotonic()
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_name(self.path.name + ".partial")
        partial.write_text(self.state.model_dump_json(indent=2))
        partial.replace(self.path)


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return "under a minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours < 24 else f"{hours // 24} d {hours % 24} h"


def progress_line(state: RunState) -> str:
    """'4.1/29.1 h audio, ~46 min left'."""
    line = f"{state.audio_done_s / 3600:.1f}/{state.audio_total_s / 3600:.1f} h audio"
    if state.lessons_failed:
        line += f", {state.lessons_failed} failed"
    if state.remaining_s and state.lessons_done + state.lessons_failed < state.lessons_total:
        line += f", {'' if state.remaining_s < 60 else '~'}{format_duration(state.remaining_s)} left"
    return line
