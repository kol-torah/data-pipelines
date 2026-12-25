"""The page for checking divisions (routers/splitting.py)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import Catalogue
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_splitting import asked, every, item, ranges

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.main import app
from data_pipelines.admin_lab_api.routers.splitting import get_store
from data_pipelines.db import Lesson
from data_pipelines.splitting.items import Item
from data_pipelines.splitting.settings import ModelSetting
from data_pipelines.splitting.store import Attempt, Reference, Run, Store, WindowRun
from data_pipelines.splitting.text import LessonText
from data_pipelines.splitting.windows import Window

URL = "/api/splitting"


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data", tmp_path / "evaluation")


@pytest.fixture
def client(db: Session, store: Store) -> Iterator[TestClient]:
    app.dependency_overrides |= {get_db: lambda: db, get_store: lambda: store}
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def lesson(catalogue: Catalogue) -> Lesson:
    return catalogue.lesson(catalogue.series("s"))


def text(lesson: Lesson, last: str = "דבר") -> LessonText:
    lines = every(10_000, 12, {12: last})
    return LessonText(lesson_id=lesson.id, series_slug="r-eliyaho-q-a", main="a", second="b", lines=lines)


def run(of: LessonText, name: str, minute: int, items: list[Item] | None) -> Run:
    attempt = Attempt(problems=[], elapsed_s=60, input_tokens=1, output_tokens=1, cost_usd=0.01, raw={})
    window = Window(first=1, last=12, clean_start=True)
    return Run(
        run_id=f"{name}-{minute}", lesson_id=of.lesson_id, text_id=of.text_id, setting_name=name,
        setting=ModelSetting(model="m"), created_at=datetime(2026, 12, 24, 9, minute, tzinfo=UTC),
        windows=[WindowRun(window=window, attempts=[attempt], items=items)], items=items or [],
    )  # fmt: skip


def test_divisions_of_a_lesson(client: TestClient, store: Store, lesson: Lesson, tmp_path: Path) -> None:
    assert client.get(URL).json() == [] and client.get(f"{URL}/{lesson.id}").status_code == 404
    old, new = text(lesson, "ישן"), text(lesson)
    for t in (old, new):
        store.save_text(t)
    store.save_run(run(old, "qwen", 1, [asked((1, 1), (2, 2))]))
    store.save_run(run(new, "qwen", 2, [asked((1, 1), (2, 6)), item(lines=ranges((7, 12)))]))
    store.save_run(run(new, "luna", 3, None))
    references = tmp_path / "evaluation" / "references"
    references.mkdir(parents=True)
    reference = Reference(text_id=new.text_id, items=[asked((1, 1), (2, 6))], doubts=[])
    (references / f"{lesson.id}.json").write_text(reference.model_dump_json(), encoding="utf-8")

    [row] = client.get(URL).json()
    assert (row["runs"], row["has_reference"], row["marked"]) == (3, True, 0)
    view = client.get(f"{URL}/{lesson.id}").json()
    assert view["text_id"] == new.text_id and view["outdated_runs"] == 1 and len(view["lines"]) == 12
    assert [d["name"] for d in view["divisions"]] == ["reference", "luna", "qwen"]
    claude, luna, qwen = view["divisions"]
    assert claude["checks"]["uncovered"] == [{"first": 7, "last": 12}] and claude["score"] is None
    assert luna["failed"] == [{"first": 1, "last": 12}] and luna["score"]["missed"] == 1
    assert qwen["score"]["found"] == 1 and qwen["elapsed_s"] == 60 and qwen["failed"] == []


def test_marks_are_kept(client: TestClient, store: Store, lesson: Lesson) -> None:
    marks = {"items": [], "missing": [{"text_id": "t", "line": 4, "note": ""}]}
    assert client.put(f"{URL}/{lesson.id}/marks", json=marks).status_code == 404
    store.save_text(text(lesson))
    store.save_run(run(text(lesson), "qwen", 1, []))
    assert client.put(f"{URL}/{lesson.id}/marks", json=marks).json() == marks
    assert client.get(f"{URL}/{lesson.id}").json()["marks"] == marks
    assert client.get(URL).json()[0]["marked"] == 1
