"""What an audio run is doing, for whoever isn't watching its terminal.

A run writes its state to RUN_STATE_PATH as it goes: which pass, which lesson, how much
of the pass's audio is done and an estimate of what is left. The admin app reads it
(routers/pipeline.py), together with whether the run's advisory lock is still held, so a
run that died without finishing shows as interrupted rather than running forever.

One file, overwritten: it describes the latest run only. The record of what was done is
the database (stage_runs, diarizations, transcripts), not this.
"""

import os
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, computed_field

from data_pipelines.config import REPO_ROOT
from data_pipelines.pipelines.audio.state import LessonJob

RUN_STATE_PATH = REPO_ROOT / "data" / "run-state" / "audio.json"
RECENT = 10


class RunStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    # A pass stopped after repeated failures.
    ABORTED = "aborted"
    # Ctrl-C, or an error outside any one lesson.
    STOPPED = "stopped"


class CurrentLesson(BaseModel):
    lesson_id: int
    series_slug: str
    duration_s: float
    started_at: datetime


class FinishedLesson(BaseModel):
    lesson_id: int
    series_slug: str
    ok: bool
    elapsed_s: float
    duration_s: float
    # What came of it: the transcript's status, the error.
    note: str | None


class PassProgress(BaseModel):
    label: str
    lessons_total: int
    lessons_done: int = 0
    lessons_failed: int = 0
    audio_total_s: float
    audio_done_s: float = 0.0
    # Processing time of the lessons done so far, for the estimate.
    elapsed_s: float = 0.0
    started_at: datetime
    ended_at: datetime | None = None
    aborted: bool = False

    @computed_field
    @property
    def remaining_s(self) -> float | None:
        """At the pass's realtime factor so far."""
        if self.audio_done_s <= 0:
            return None
        return (self.audio_total_s - self.audio_done_s) * self.elapsed_s / self.audio_done_s


class RunState(BaseModel):
    pid: int
    # The command line's selection, for display ("--manifest evaluation/qa/pilot.toml").
    selection: str
    started_at: datetime
    updated_at: datetime
    ended_at: datetime | None = None
    status: RunStatus = RunStatus.RUNNING
    error: str | None = None
    passes: list[PassProgress] = []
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


class RunTracker:
    """Keeps RUN_STATE_PATH current. Every change is written whole, under a temporary
    name and renamed, so a reader never sees half a file. With path None it only keeps
    count (a pass run without a run around it: tests)."""

    def __init__(self, selection: str, path: Path | None = RUN_STATE_PATH) -> None:
        self.path = path
        started = now()
        self.state = RunState(pid=os.getpid(), selection=selection, started_at=started, updated_at=started)
        self._write()

    @property
    def pass_(self) -> PassProgress:
        return self.state.passes[-1]

    def start_pass(self, label: str, jobs: list[LessonJob]) -> None:
        self.state.passes.append(
            PassProgress(
                label=label,
                lessons_total=len(jobs),
                audio_total_s=sum(job.duration_s for job in jobs),
                started_at=now(),
            )
        )
        self._write()

    def start_lesson(self, job: LessonJob) -> None:
        self.state.current = CurrentLesson(
            lesson_id=job.lesson_id, series_slug=job.series_slug, duration_s=job.duration_s, started_at=now()
        )
        self._write()

    def finish_lesson(self, job: LessonJob, *, ok: bool, elapsed_s: float, note: str | None) -> None:
        p = self.pass_
        if ok:
            p.lessons_done += 1
        else:
            p.lessons_failed += 1
        # A failure's time counts too: it is time the pass spent.
        p.audio_done_s += job.duration_s
        p.elapsed_s += elapsed_s
        self.state.current = None
        finished = FinishedLesson(
            lesson_id=job.lesson_id,
            series_slug=job.series_slug,
            ok=ok,
            elapsed_s=elapsed_s,
            duration_s=job.duration_s,
            note=note,
        )
        self.state.recent = [finished, *self.state.recent][:RECENT]
        self._write()

    def end_pass(self, *, aborted: bool) -> None:
        self.pass_.ended_at = now()
        self.pass_.aborted = aborted
        self._write()

    def finish(self, status: RunStatus, error: str | None = None) -> None:
        self.state.status = status
        self.state.error = error
        self.state.ended_at = now()
        self.state.current = None
        self._write()

    def _write(self) -> None:
        self.state.updated_at = now()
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
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def progress_line(p: PassProgress) -> str:
    """'7/30 lessons, 4.1/29.1 h audio, ~46 min left'."""
    done = p.lessons_done + p.lessons_failed
    line = f"{done}/{p.lessons_total} lessons, {p.audio_done_s / 3600:.1f}/{p.audio_total_s / 3600:.1f} h audio"
    if p.lessons_failed:
        line += f", {p.lessons_failed} failed"
    remaining = p.remaining_s
    if remaining is not None and done < p.lessons_total:
        line += f", {'' if remaining < 60 else '~'}{format_duration(remaining)} left"
    return line
