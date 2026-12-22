"""The audio stages' tables (m1-transcripts-plan.md §3), against the test database."""

from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from data_pipelines.db import (
    Base,
    CheckStatus,
    Diarization,
    EffortRequest,
    HoldReason,
    HoldSource,
    Lesson,
    LessonHold,
    Stage,
    StageRun,
    StageRunStatus,
    Transcript,
    Transcription,
    TranscriptReference,
)
from data_pipelines.lab import models as _lab_models  # noqa: F401  (lab.lab_jobs on Base)
from data_pipelines.pipelines.discover.reset_series import LessonsHaveArtifacts, delete_series_lessons
from conftest import Catalogue

NOW = datetime(2026, 12, 21, tzinfo=UTC)


def stage_run(db: Session, lesson: Lesson, stage: Stage = Stage.DIARIZE, status=StageRunStatus.OK) -> StageRun:
    run = StageRun(
        lesson_id=lesson.id,
        stage=stage,
        config_name=None if stage == Stage.DIARIZE else "turbo_greedy",
        status=status,
        params={},
        started_at=NOW,
        ended_at=NOW,
        git_sha="abc",
        git_dirty=False,
    )
    db.add(run)
    db.flush()
    return run


def diarization(db: Session, lesson: Lesson, *, active: bool) -> Diarization:
    row = Diarization(
        lesson_id=lesson.id,
        stage_run_id=stage_run(db, lesson).id,
        audio_hash="h",
        model_id="m",
        params={},
        result={},
        is_active=active,
    )
    db.add(row)
    db.flush()
    return row


def transcript(db: Session, lesson: Lesson, diarization_row: Diarization, *, active: bool) -> Transcript:
    row = Transcript(
        lesson_id=lesson.id,
        stage_run_id=stage_run(db, lesson, Stage.TRANSCRIBE).id,
        diarization_id=diarization_row.id,
        audio_hash="h",
        config_name="turbo_greedy",
        model_id="m",
        params={},
        result={},
        check_status=CheckStatus.PASSED,
        is_active=active,
    )
    db.add(row)
    db.flush()
    return row


def hold(db: Session, lesson: Lesson, reason: HoldReason, resolved: bool = False) -> LessonHold:
    row = LessonHold(
        lesson_id=lesson.id,
        reason=reason,
        source=HoldSource.AUTO,
        created_by="eligibility",
        resolved_at=NOW if resolved else None,
    )
    db.add(row)
    db.flush()
    return row


def test_the_models_match_the_migrations(db_engine: Engine) -> None:
    def include(obj, name, type_, reflected, compare_to) -> bool:
        return not (type_ == "table" and obj.info.get("is_view"))

    with db_engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"include_schemas": True, "include_object": include}
        )
        assert compare_metadata(context, Base.metadata) == []


def test_one_active_diarization_per_lesson(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    diarization(db, lesson, active=True)
    diarization(db, lesson, active=False)
    diarization(db, lesson, active=False)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            diarization(db, lesson, active=True)


def test_one_active_transcript_per_lesson(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    d = diarization(db, lesson, active=True)
    transcript(db, lesson, d, active=True)
    transcript(db, lesson, d, active=False)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            transcript(db, lesson, d, active=True)


def test_one_open_hold_per_lesson_and_reason(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    hold(db, lesson, HoldReason.SHARED_AUDIO, resolved=True)
    hold(db, lesson, HoldReason.SHARED_AUDIO)
    hold(db, lesson, HoldReason.SHORT)
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            hold(db, lesson, HoldReason.SHARED_AUDIO)


def test_check_constraints_reject_unknown_values(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            hold(db, lesson, "bored")  # type: ignore[arg-type]
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            stage_run(db, lesson, status="maybe")  # type: ignore[arg-type]


def test_enum_columns_load_as_enums(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    hold(db, lesson, HoldReason.SHORT)
    db.expire_all()
    loaded = db.scalars(select(LessonHold)).one()
    assert type(loaded.reason) is HoldReason
    assert type(loaded.source) is HoldSource


def test_reset_refuses_a_series_with_a_diarized_lesson(db: Session, catalogue: Catalogue) -> None:
    series = catalogue.series("s")
    catalogue.lesson(series)
    diarization(db, catalogue.lesson(series), active=True)
    with pytest.raises(LessonsHaveArtifacts):
        delete_series_lessons(db, series)
    assert len(list(db.scalars(select(Lesson).where(Lesson.series_id == series.id)))) == 2


def test_a_forced_reset_deletes_transcripts_and_diarizations(db: Session, catalogue: Catalogue) -> None:
    series = catalogue.series("s")
    lesson = catalogue.lesson(series)
    d = diarization(db, lesson, active=False)
    transcript(db, lesson, d, active=False)
    transcript(db, lesson, diarization(db, lesson, active=True), active=True)
    whole = Transcription(
        lesson_id=lesson.id, stage_run_id=stage_run(db, lesson, Stage.TRANSCRIBE).id, diarization_id=d.id,
        audio_hash="h", config_name="a", model_id="a", params={}, effort=1, result={},
    )
    db.add(whole)
    db.flush()
    more = stage_run(db, lesson, Stage.TRANSCRIBE)
    db.add_all([
        Transcription(
            lesson_id=lesson.id, stage_run_id=more.id, diarization_id=d.id, whole_id=whole.id,
            audio_hash="h", config_name="b", model_id="b", params={}, effort=2, result={},
        ),
        EffortRequest(
            lesson_id=lesson.id, stage=Stage.TRANSCRIBE, base_run_id=whole.stage_run_id, effort=2, kind="gap",
            reason="gap", start_ms=0, end_ms=5_000, done_run_id=more.id,
        ),
        TranscriptReference(
            lesson_id=lesson.id, audio_hash="h", start_ms=0, end_ms=1_000, before="", after="", text="א",
        ),
    ])
    db.flush()
    other = catalogue.lesson(catalogue.series("other"))
    kept = transcript(db, other, diarization(db, other, active=True), active=True)

    assert delete_series_lessons(db, series, force=True) == 1
    assert db.scalars(select(Transcript.id)).all() == [kept.id]
    assert db.scalars(select(Transcription)).all() == [] and db.scalars(select(EffortRequest)).all() == []
    assert db.scalars(select(TranscriptReference)).all() == []
    assert db.scalars(select(Diarization.id)).all() == [kept.diarization_id]
    assert db.scalars(select(StageRun.lesson_id).distinct()).all() == [other.id]


def test_the_admin_reset_needs_force_for_a_transcribed_series(db: Session, catalogue: Catalogue) -> None:
    from fastapi.testclient import TestClient

    from data_pipelines.admin_lab_api.db import get_db
    from data_pipelines.admin_lab_api.main import app

    series = catalogue.series("s")
    lesson = catalogue.lesson(series)
    transcript(db, lesson, diarization(db, lesson, active=True), active=True)
    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        preview = client.get(f"/api/series/{series.id}/reset").json()
        assert preview["transcribed_lesson_count"] == 1
        assert "transcripts" in preview["warning"]
        assert client.post(f"/api/series/{series.id}/reset").status_code == 409
        assert db.scalars(select(Transcript)).all() != []
        response = client.post(f"/api/series/{series.id}/reset?force=true")
        assert response.status_code == 200
        assert response.json() == {"deleted_count": 1}
        assert db.scalars(select(Transcript)).all() == []
    finally:
        app.dependency_overrides.clear()


def test_reset_deletes_holds_and_failed_runs_with_the_lessons(db: Session, catalogue: Catalogue) -> None:
    series = catalogue.series("s")
    lesson = catalogue.lesson(series)
    hold(db, lesson, HoldReason.SHORT)
    stage_run(db, lesson, status=StageRunStatus.FAILED)
    other = catalogue.lesson(catalogue.series("other"))
    hold(db, other, HoldReason.SHORT)

    assert delete_series_lessons(db, series) == 1
    assert db.scalars(select(LessonHold.lesson_id)).all() == [other.id]
    assert db.scalars(select(StageRun)).all() == []


def test_the_migration_downgrades_and_upgrades_again(db_engine: Engine) -> None:
    from alembic import command
    from alembic.config import Config

    from data_pipelines.config import REPO_ROOT

    with db_engine.begin() as connection:
        config = Config(str(REPO_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.downgrade(config, "e67f66e8cfe4")
        command.upgrade(config, "head")
