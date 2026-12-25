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
from data_pipelines.pipelines.audio.progress import RunStatus, RunTracker, format_duration, progress_line, read_run_state
from data_pipelines.pipelines.audio.state import LessonJob, LessonWork, audio_lock


def work(*minutes: float, diarize: bool = True) -> list[LessonWork]:
    return [
        LessonWork(LessonJob(i, "s", f"k{i}", "h", m * 60), diarize, ("a",)) for i, m in enumerate(minutes, 1)
    ]


def test_the_state_file_follows_the_run(tmp_path: Path) -> None:
    path = tmp_path / "audio.json"
    tracker = RunTracker("--all", path)
    first, second = work(10, 20)
    tracker.plan([first, second])
    tracker.start_lesson(first)
    state = read_run_state(path)
    assert state is not None and state.current is not None
    assert (state.current.lesson_id, state.current.steps_total) == (1, 2)
    tracker.step("diarize: embeddings", 3, 7)
    tracker.finish_step("diarize", 1)
    tracker.finish_step("transcribe: a", 1)
    tracker.finish_lesson(ok=True, note="fine")
    tracker.start_lesson(second)
    tracker.finish_lesson(ok=False, note="boom")
    tracker.finish(RunStatus.DONE)

    state = read_run_state(path)
    assert state is not None and state.status == RunStatus.DONE and state.current is None
    assert (state.lessons_total, state.lessons_done, state.lessons_failed) == (2, 1, 1)
    assert (state.audio_total_s, state.audio_done_s) == (1800, 1800)
    assert [(r.lesson_id, r.ok, r.note) for r in state.recent] == [(2, False, "boom"), (1, True, "fine")]
    assert not path.with_name("audio.json.partial").exists()


def test_the_estimate_knows_what_each_step_costs() -> None:
    tracker = RunTracker("x", None)
    # The first lesson has its diarization already; the second needs both.
    [first] = work(30, diarize=False)
    _, second, third = work(1, 30, 60)
    tracker.plan([first, second, third])
    tracker.start_lesson(first)
    tracker.finish_step("transcribe: a", 10)
    # Nothing was diarized yet, so there is no telling.
    assert tracker.state.remaining_s is None
    tracker.finish_lesson(ok=True, note="")
    tracker.start_lesson(second)
    tracker.finish_step("diarize", 60)
    # Left: 30 + 60 min to transcribe at 10 s per 30 min, and 60 to diarize at 60 s per 30.
    assert tracker.state.remaining_s == pytest.approx(30 + 120)
    tracker.finish_step("transcribe: a", 10)
    tracker.finish_lesson(ok=True, note="")
    assert tracker.state.remaining_s == pytest.approx(20 + 120)
    assert progress_line(tracker.state) == "1.0/2.0 h audio, ~2 min left"


def test_format_duration() -> None:
    assert [format_duration(s) for s in (20, 600, 5_400, 400_000)] == ["under a minute", "10 min", "1 h 30 min", "4 d 15 h"]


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
    tracker.plan(work(10))
    # Says it is running, but no run holds the lock: it was killed.
    view = client.get("/api/pipeline/run").json()
    assert (view["status"], view["lock_held"]) == ("interrupted", False)
    assert view["state"]["remaining_s"] is None

    with audio_lock(db_engine):
        view = client.get("/api/pipeline/run").json()
        assert (view["status"], view["lock_held"]) == ("running", True)

    tracker.finish(RunStatus.DONE)
    assert client.get("/api/pipeline/run").json()["status"] == "done"
