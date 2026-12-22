"""Comparing models and correcting passages (routers/comparison.py)."""

from collections.abc import Iterator

import pytest
from conftest import Catalogue
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_audio_state import ATTEMPT, job, output
from test_transcription_state import raw

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.main import app
from data_pipelines.admin_lab_api.routers import comparison
from data_pipelines.db import Lesson
from data_pipelines.pipelines.audio.state import record_diarization
from data_pipelines.pipelines.audio.transcription_state import needs_transcription, record_transcription
from data_pipelines.processing.turns import DiarizationTurn

URL = "/api/pipeline/comparisons"


@pytest.fixture
def client(db: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(comparison, "_configured", lambda: {"turbo", "large", "new-model"})
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def lesson(db: Session, catalogue: Catalogue) -> Lesson:
    lesson = catalogue.lesson(catalogue.series("s"))
    turns = [DiarizationTurn(start_ms=0, end_ms=20_000, speaker="A")]
    record_diarization(db, job(db, lesson), output().model_copy(update={"turns": turns}), ATTEMPT)
    return lesson


def transcribe(db: Session, lesson: Lesson, config_name: str, text: str) -> None:
    [work] = needs_transcription(db, [job(db, lesson)], config_name, force=True)
    record_transcription(db, work, raw(config_name, 1, text), ATTEMPT)


def test_only_lessons_with_two_configurations_are_listed(db: Session, lesson: Lesson, client: TestClient) -> None:
    assert client.get(f"{URL}/{lesson.id}").status_code == 404
    transcribe(db, lesson, "turbo", "הרב אמר אסור לאכול")
    transcribe(db, lesson, "turbo", "הרב אמר מותר לאכול")
    assert client.get(URL).json() == []
    transcribe(db, lesson, "dropped", "הרב אמר אסור לאכול")  # not in config.toml any more
    assert client.get(URL).json() == []
    transcribe(db, lesson, "large", "הרב אמר אסור לאכול")
    [row] = client.get(URL).json()
    assert (row["lesson_id"], row["configs"], row["references"]) == (lesson.id, ["large", "turbo"], 0)
    view = client.get(f"{URL}/{lesson.id}").json()
    # One column per configuration, its latest run.
    assert [(r["config_name"], r["segments"][0]["text"]) for r in view["runs"]] == [
        ("large", "הרב אמר אסור לאכול"),
        ("turbo", "הרב אמר מותר לאכול"),
    ]
    assert view["runs"][0]["segments"][0]["speaker"] == "A" and view["speakers"] == ["A"]
    assert view["meaning_words"] == {"אסור": "אסור", "מותר": "מותר"}


def test_corrected_passages_score_every_model_even_a_later_one(db: Session, lesson: Lesson, client: TestClient) -> None:
    transcribe(db, lesson, "turbo", "הרב אמר מותר לאכול")
    transcribe(db, lesson, "large", "הרב אמר אסור לאכול")
    body = {"start_ms": 8_000, "end_ms": 10_000, "before": "הרב אמר", "after": "לאכול", "text": "אסור"}
    saved = client.post(f"{URL}/{lesson.id}/references", json=body).json()
    unclear = client.post(f"{URL}/{lesson.id}/references", json=body | {"text": None}).json()
    assert client.get(f"{URL}/{lesson.id}").json()["references"] == [saved, unclear]

    transcribe(db, lesson, "new-model", "הרב אמר אסור לאכול")
    scores = {s["config_name"]: (s["passages"], s["exact"], s["errors"]) for s in client.get(f"{URL}/scores").json()}
    # What couldn't be made out counts for nobody.
    assert scores == {"turbo": (1, 0, 1), "large": (1, 1, 0), "new-model": (1, 1, 0)}
    changed = {s["config_name"]: s["meaning_changed"] for s in client.get(f"{URL}/scores").json()}
    assert changed == {"turbo": 1, "large": 0, "new-model": 0}

    client.put(f"{URL}/references/{saved['id']}", json=body | {"text": "מותר"})
    scores = {s["config_name"]: s["exact"] for s in client.get(f"{URL}/scores").json()}
    assert scores == {"turbo": 1, "large": 0, "new-model": 0}
    assert client.delete(f"{URL}/references/{saved['id']}").status_code == 204
    assert client.delete(f"{URL}/references/{saved['id']}").status_code == 404
    assert client.get(f"{URL}/scores").json() == []
