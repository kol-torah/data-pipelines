"""The admin app's review of what the audio pipeline stored (routers/pipeline.py)."""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import Catalogue
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.main import app
from data_pipelines.admin_lab_api.routers import pipeline
from data_pipelines.db import HoldReason, Lesson
from data_pipelines.pipelines.audio.holds import add_hold
from data_pipelines.pipelines.audio.state import Attempt, Order, jobs_for, record_diarization
from data_pipelines.pipelines.audio.transcription_state import (
    PostprocessParams,
    needs_postprocessing,
    needs_transcription,
    record_postprocessed,
    record_transcription,
)
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams
from data_pipelines.processing.postprocess import Postprocessed
from data_pipelines.processing.transcript import (
    CheckStatus,
    ClipCheck,
    RawTranscription,
    WindowCheck,
    WindowedSegment,
    WindowedTranscript,
)
from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn, dominant_speaker, running_ends
from data_pipelines.processing.windows import Window

ATTEMPT = Attempt(datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 21, 0, 5, tzinfo=UTC), "abc", False)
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
    assert dominant_speaker(9_000, 12_000, TURNS, ends) == "CALLER"
    assert dominant_speaker(8_000, 11_000, TURNS, ends) == "RABBI"


def diarized(db: Session, lesson: Lesson) -> None:
    [job] = jobs_for(db, [lesson.id], Order.NEWEST)
    output = DiarizationOutput(
        turns=TURNS, embeddings=[], decoded_duration_ms=30_000, model_id="d",
        params=DiarizationParams(model_id="d"), elapsed_s=1.0, device="cpu",
    )
    record_diarization(db, job, output, ATTEMPT)


def transcribed(db: Session, lesson: Lesson, status: CheckStatus = CheckStatus.FLAGGED) -> int:
    """A transcript with these contents, recorded the way the pipeline does."""
    jobs = jobs_for(db, [lesson.id], Order.NEWEST)
    windows = [
        Window(index=0, start_ms=0, end_ms=20_000, source="diarization", speakers=["RABBI", "CALLER"]),
        Window(index=1, start_ms=25_000, end_ms=29_000, source="uncovered", speakers=[]),
    ]
    result = WindowedTranscript(
        config_name="turbo",
        config=TranscriptionConfig(model_id="m", beam_size=1),
        windows=windows,
        segments=[
            WindowedSegment(index=0, window=0, start_ms=0, end_ms=9_000, text="שלום לכולם"),
            WindowedSegment(index=1, window=0, start_ms=10_000, end_ms=13_000, text="שאלה"),
            WindowedSegment(index=2, window=1, start_ms=25_000, end_ms=29_000, text="אה אה אה"),
        ],
        window_checks=[
            WindowCheck(window=0, problem="repetition", retried_with="large", resolved=True),
            WindowCheck(window=1, problem="repetition", retried_with="large", resolved=False),
        ],
        clip_checks=[ClipCheck(at_ms=5_000, expected_offset_ms=-120, matched=True, clip_words=9, matched_share=0.9)],
        decoded_duration_ms=30_000,
        elapsed_s=1.0,
        device="cpu",
    )
    [work] = needs_transcription(db, jobs, "turbo", force=True)
    raw = RawTranscription(
        config_name="turbo", config=result.config, effort=1, windows=windows, sections=[],
        decoded_duration_ms=30_000, elapsed_s=1.0, device="cpu",
    )
    record_transcription(db, work, raw, ATTEMPT)
    [post] = needs_postprocessing(db, jobs, ["turbo"])
    params = PostprocessParams(thresholds=CheckThresholds(), max_effort=1)
    row = record_postprocessed(db, post, Postprocessed(result, status, []), params, ATTEMPT, activate=True)
    assert row is not None
    return row.id


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_lesson_view(db: Session, catalogue: Catalogue, client: TestClient) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    assert client.get(f"/api/pipeline/lessons/{lesson.id}").json()["transcript"] is None
    diarized(db, lesson)
    first = transcribed(db, lesson, CheckStatus.FAILED)
    second = transcribed(db, lesson)

    view = client.get(f"/api/pipeline/lessons/{lesson.id}").json()
    assert [s["speaker"] for s in view["diarization"]["speakers"]] == ["RABBI", "CALLER"]
    assert view["diarization"]["speakers"][0]["share"] == pytest.approx(17 / 20)
    assert [t["id"] for t in view["transcripts"]] == [second, first]
    transcript = view["transcript"]
    assert transcript["id"] == second and transcript["check_status"] == "flagged" and not transcript["stale"]
    assert [(s["speaker"], s["problems"], s["from_retry"]) for s in transcript["segments"]] == [
        ("RABBI", [], True),
        ("CALLER", [], True),
        (None, ["repetition"], False),
    ]
    assert transcript["words_per_minute"] == pytest.approx(6 / 0.5)

    older = client.get(f"/api/pipeline/lessons/{lesson.id}?transcript={first}").json()["transcript"]
    assert older["id"] == first and not older["is_active"]
    assert client.get(f"/api/pipeline/lessons/{lesson.id}?transcript=0").status_code == 404

    # Diarized again: the transcript is shown against the diarization it was made from.
    diarized(db, lesson)
    view = client.get(f"/api/pipeline/lessons/{lesson.id}").json()
    assert view["transcript"]["stale"]
    assert view["diarization"]["id"] == view["transcript"]["diarization_id"]


def test_manifest(db: Session, catalogue: Catalogue, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    series = catalogue.series("s")
    done, waiting = catalogue.lesson(series), catalogue.lesson(series)
    diarized(db, done)
    transcribed(db, done)
    add_hold(db, waiting.id, HoldReason.OTHER, "silent", "test")
    path = tmp_path / "m.toml"
    path.write_text(
        f'[[episode]]\nlesson = {done.id}\nreason = "a"\n\n[[episode]]\nlesson = {waiting.id}\nreason = "b"\n'
    )
    monkeypatch.setitem(pipeline.MANIFESTS, "test", path)

    rows = client.get("/api/pipeline/manifests/test").json()
    assert [r["lesson_id"] for r in rows] == [done.id, waiting.id]
    assert rows[0] | {"series_name_he": None, "title_he": None, "series_slug": None} == {
        "lesson_id": done.id, "reason": "a", "title_he": None, "series_slug": None, "series_name_he": None,
        "duration_ms": 30_000, "speakers": 2, "transcript_status": "flagged", "config_name": "turbo",
        "segments": 3, "unresolved_windows": 1, "unresolved_speech_ms": 4_000,
        "worst_clip_offset_ms": 120, "unmatched_clips": 0, "open_holds": [],
    }
    assert rows[1]["transcript_status"] is None and rows[1]["open_holds"] == ["other"]
    assert client.get("/api/pipeline/manifests/nope").status_code == 404
