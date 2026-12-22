"""An audio run's account of itself (pipelines/audio/progress.py) and the admin app's
view of it."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.main import app
from data_pipelines.pipelines.audio import progress
from data_pipelines.pipelines.audio.passes import run_pass
from data_pipelines.pipelines.audio.progress import RunStatus, RunTracker, progress_line, read_run_state
from data_pipelines.pipelines.audio.state import LessonJob, audio_lock


def jobs(*minutes: float) -> list[LessonJob]:
    return [LessonJob(i, "s", f"k{i}", "h", m * 60) for i, m in enumerate(minutes, 1)]


def test_a_pass_keeps_the_state_file_current(tmp_path: Path) -> None:
    path = tmp_path / "audio.json"
    tracker = RunTracker("--manifest pilot.toml", path)
    seen: list[int | None] = []

    def process(job: LessonJob) -> str:
        # While a lesson runs, the file names it.
        state = read_run_state(path)
        assert state is not None
        seen.append(state.current.lesson_id if state.current else None)
        if job.lesson_id == 2:
            raise RuntimeError("boom")
        return "passed"

    run_pass("diarize", jobs(10, 20, 30), process, lambda job, error: None, quiet=True, tracker=tracker)
    tracker.finish(RunStatus.DONE)

    state = read_run_state(path)
    assert state is not None and seen == [1, 2, 3]
    assert state.status == RunStatus.DONE and state.current is None and state.ended_at is not None
    [p] = state.passes
    assert (p.lessons_total, p.lessons_done, p.lessons_failed, p.audio_total_s) == (3, 2, 1, 3600)
    assert p.ended_at is not None and not p.aborted
    assert [(r.lesson_id, r.ok, r.note) for r in state.recent] == [(3, True, "passed"), (2, False, "RuntimeError('boom')"), (1, True, "passed")]
    assert not path.with_name("audio.json.partial").exists()


def test_progress_line_and_estimate(tmp_path: Path) -> None:
    tracker = RunTracker("x", None)
    tracker.start_pass("transcribe", jobs(30, 30, 60))
    [first, *_] = jobs(30)
    assert tracker.pass_.remaining_s is None
    tracker.finish_lesson(first, ok=True, elapsed_s=60, note=None)
    # 30 min of audio in 60 s: the other 90 min take 180 s.
    assert tracker.pass_.remaining_s == pytest.approx(180)
    assert progress_line(tracker.pass_) == "1/3 lessons, 0.5/2.0 h audio, ~3 min left"
    tracker.finish_lesson(first, ok=True, elapsed_s=60, note=None)
    assert progress_line(tracker.pass_) == "2/3 lessons, 1.0/2.0 h audio, ~2 min left"
    assert not (tmp_path / "audio.json").exists()
    tracker.start_pass("x", jobs(60, 0.5))
    tracker.finish_lesson(jobs(60)[0], ok=True, elapsed_s=60, note=None)
    assert progress_line(tracker.pass_).endswith(", under a minute left")


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_run_endpoint(client: TestClient, db_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "audio.json"
    monkeypatch.setattr(progress, "RUN_STATE_PATH", path)
    assert client.get("/api/pipeline/run").json() == {"state": None, "lock_held": False, "status": None}

    tracker = RunTracker("--lesson 13", path)
    tracker.start_pass("diarize", jobs(10))
    # Says it is running, but no run holds the lock: it was killed.
    view = client.get("/api/pipeline/run").json()
    assert (view["status"], view["lock_held"]) == ("interrupted", False)
    assert view["state"]["passes"][0]["remaining_s"] is None

    with audio_lock(db_engine):
        view = client.get("/api/pipeline/run").json()
        assert (view["status"], view["lock_held"]) == ("running", True)

    tracker.finish(RunStatus.DONE)
    assert client.get("/api/pipeline/run").json()["status"] == "done"
