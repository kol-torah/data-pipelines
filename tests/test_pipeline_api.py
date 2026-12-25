"""What the admin app shows of a lesson the audio pipeline processed (routers/pipeline.py)."""

from collections.abc import Iterator

import pytest
from conftest import Catalogue
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_audio_state import ATTEMPT, job, output, raw

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.main import app
from data_pipelines.config import get_settings
from data_pipelines.db import HoldReason
from data_pipelines.pipelines.audio.holds import add_hold
from data_pipelines.pipelines.audio.state import record_diarization, record_transcription
from data_pipelines.processing.turns import DiarizationTurn, dominant_speaker, running_ends

TURNS = [
    DiarizationTurn(start_ms=0, end_ms=10_000, speaker="RABBI"),
    DiarizationTurn(start_ms=10_000, end_ms=13_000, speaker="CALLER"),
    DiarizationTurn(start_ms=13_000, end_ms=20_000, speaker="RABBI"),
]


def test_dominant_speaker() -> None:
    long_first = [DiarizationTurn(start_ms=0, end_ms=100, speaker="A"), DiarizationTurn(start_ms=10, end_ms=20, speaker="B")]
    ends = running_ends(long_first)
    # A turn that began long before the span, and outlasts a later short one, is found.
    assert dominant_speaker(50, 60, long_first, ends) == "A"
    assert dominant_speaker(9, 21, long_first, ends) == "A"
    assert dominant_speaker(100, 200, long_first, ends) is None
    ends = running_ends(TURNS)
    assert dominant_speaker(9_000, 13_000, TURNS, ends) == "CALLER"
    assert dominant_speaker(8_000, 11_000, TURNS, ends) == "RABBI"


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_lesson_view(db: Session, catalogue: Catalogue, client: TestClient) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    url = f"/api/pipeline/lessons/{lesson.id}"
    add_hold(db, lesson.id, HoldReason.OTHER, "why", "test")
    view = client.get(url).json()
    assert not view["diarized"] and view["lines"] == [] and [h["note"] for h in view["holds"]] == ["why"]

    diarization = record_diarization(db, job(db, lesson), output().model_copy(update={"turns": TURNS}), ATTEMPT)
    view = client.get(url).json()
    assert [(s["speaker"], s["share"]) for s in view["speakers"]] == [("S1", 0.85), ("S2", 0.15)]

    first, *others = get_settings().audio.transcriptions
    record_transcription(db, job(db, lesson), diarization.id, raw(first), ATTEMPT)
    view = client.get(url).json()
    # The text is put together from all the transcriptions.
    assert view["lines"] == [] and [t["config_name"] for t in view["transcriptions"]] == [first]
    assert view["transcriptions"][0]["problems"] == ["only 3 words a minute"]
    for name in others:
        record_transcription(db, job(db, lesson), diarization.id, raw(name), ATTEMPT)
    view = client.get(url).json()
    assert [(x["speaker"], x["text"]) for x in view["lines"]] == [("S1", "שלום")]
    assert view["missed"] == []
    assert client.get("/api/pipeline/lessons/999999999").status_code == 404
