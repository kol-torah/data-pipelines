"""What each lesson still needs, recording attempts, and the run lock
(pipelines/audio/state.py)."""

from datetime import UTC, datetime

import pytest
from conftest import Catalogue
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from data_pipelines.db import (
    Diarization,
    HoldReason,
    Lesson,
    LessonUnavailability,
    Stage,
    StageRun,
    StageRunStatus,
    Transcription,
    UnavailabilityReason,
)
from data_pipelines.pipelines.audio.holds import add_hold
from data_pipelines.pipelines.audio.state import (
    AnotherRunActive,
    Attempt,
    LessonJob,
    Order,
    audio_lock,
    check_explicit,
    current_diarization,
    current_transcription,
    jobs_for,
    record_diarization,
    record_failure,
    record_transcription,
    work_for,
)
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams, SpeakerEmbedding
from data_pipelines.processing.transcript import RawSection, RawSegment, RawTranscription, SectionKind
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window

ATTEMPT = Attempt(datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 21, 0, 5, tzinfo=UTC), "abc", False)
MODELS = ["a", "b"]


def output(duration_ms: int = 600_000) -> DiarizationOutput:
    return DiarizationOutput(
        turns=[DiarizationTurn(start_ms=0, end_ms=20_000, speaker="SPEAKER_00")],
        embeddings=[SpeakerEmbedding(speaker="SPEAKER_00", vector=[0.5, -0.5]), SpeakerEmbedding(speaker="X", vector=None)],
        decoded_duration_ms=duration_ms,
        model_id="d",
        params=DiarizationParams(model_id="d"),
        elapsed_s=1.0,
        device="cpu",
    )


def raw(config_name: str, text: str = "שלום") -> RawTranscription:
    """One 20 s window with one segment."""
    return RawTranscription(
        config_name=config_name,
        config=TranscriptionConfig(model_id=config_name, beam_size=1),
        windows=[Window(index=0, start_ms=0, end_ms=20_000, source="diarization", speakers=["SPEAKER_00"])],
        sections=[
            RawSection(kind=SectionKind.WINDOW, start_ms=0, end_ms=20_000, segments=[RawSegment(0, 20_000, text)])
        ],
        decoded_duration_ms=20_000,
        elapsed_s=1.0,
        device="cpu",
    )


def job(db: Session, lesson: Lesson) -> LessonJob:
    return jobs_for(db, [lesson.id], Order.NEWEST)[0]


def needs(db: Session, lesson: Lesson, *, retry_failed: bool = False) -> tuple[bool, tuple[str, ...]] | None:
    work = work_for(db, [job(db, lesson)], MODELS, retry_failed=retry_failed)
    return (work[0].diarize, work[0].transcribe) if work else None


def diarize(db: Session, lesson: Lesson) -> Diarization:
    return record_diarization(db, job(db, lesson), output(), ATTEMPT)


def transcribe(db: Session, lesson: Lesson, config_name: str) -> Transcription:
    diarization = current_diarization(db, lesson.id)
    assert diarization is not None
    return record_transcription(db, job(db, lesson), diarization.id, raw(config_name), ATTEMPT)


def fail(db: Session, lesson: Lesson, config_name: str | None) -> None:
    # record_failure rolls back whatever the failed attempt left in the session, which
    # in a test would include the uncommitted catalogue rows.
    db.commit()
    stage = Stage.DIARIZE if config_name is None else Stage.TRANSCRIBE
    record_failure(db, lesson.id, stage, config_name, {}, ATTEMPT, None, "boom")


@pytest.fixture
def lesson(catalogue: Catalogue) -> Lesson:
    return catalogue.lesson(catalogue.series("s"))


def test_a_lesson_needs_each_step_until_it_is_recorded(db: Session, lesson: Lesson) -> None:
    assert needs(db, lesson) == (True, ("a", "b"))
    diarize(db, lesson)
    assert needs(db, lesson) == (False, ("a", "b"))
    transcribe(db, lesson, "b")
    assert needs(db, lesson) == (False, ("a",))
    transcribe(db, lesson, "a")
    assert needs(db, lesson) is None


def test_a_changed_file_makes_everything_stale(db: Session, lesson: Lesson) -> None:
    diarize(db, lesson)
    transcribe(db, lesson, "a")
    assert lesson.audio_file is not None
    lesson.audio_file.content_hash = "new file"
    db.flush()
    assert needs(db, lesson) == (True, ("a", "b"))
    assert current_diarization(db, lesson.id) is None


def test_a_new_diarization_makes_the_transcriptions_stale(db: Session, lesson: Lesson) -> None:
    first = diarize(db, lesson)
    transcribe(db, lesson, "a")
    second = diarize(db, lesson)
    assert needs(db, lesson) == (False, ("a", "b"))
    assert current_transcription(db, second, "a") is None
    rows = {row.id: row.is_active for row in db.scalars(select(Diarization).where(Diarization.lesson_id == lesson.id))}
    assert rows == {first.id: False, second.id: True}


def test_the_current_transcription_is_the_latest(db: Session, lesson: Lesson) -> None:
    diarization = diarize(db, lesson)
    transcribe(db, lesson, "a")
    second = transcribe(db, lesson, "a")
    current = current_transcription(db, diarization, "a")
    assert current is not None and current.id == second.id
    assert RawTranscription.model_validate(current.result) == raw("a")
    run = db.get(StageRun, second.stage_run_id)
    assert run is not None and (run.config_name, run.audio_duration_ms, run.status) == ("a", 20_000, StageRunStatus.OK)


def test_a_failed_diarization_waits_for_retry_failed(db: Session, lesson: Lesson) -> None:
    fail(db, lesson, None)
    assert needs(db, lesson) is None
    assert needs(db, lesson, retry_failed=True) == (True, ("a", "b"))
    run = db.scalars(select(StageRun).where(StageRun.lesson_id == lesson.id)).one()
    assert (run.status, run.error, run.stage) == (StageRunStatus.FAILED, "boom", Stage.DIARIZE)


def test_a_failed_transcription_leaves_the_other_model_to_do(db: Session, lesson: Lesson) -> None:
    diarize(db, lesson)
    fail(db, lesson, "a")
    assert needs(db, lesson) == (False, ("b",))
    assert needs(db, lesson, retry_failed=True) == (False, ("a", "b"))
    transcribe(db, lesson, "a")
    transcribe(db, lesson, "b")
    assert needs(db, lesson, retry_failed=True) is None


def test_embeddings_are_stored(db: Session, lesson: Lesson) -> None:
    stored = DiarizationOutput.model_validate(diarize(db, lesson).result)
    assert [e.vector for e in stored.embeddings] == [[0.5, -0.5], None]


def test_named_lessons_may_be_outside_the_series_but_not_held_or_unstored(db: Session, catalogue: Catalogue) -> None:
    s = catalogue.series("s")
    fine, held, unstored, gone = (catalogue.lesson(s), catalogue.lesson(s), catalogue.lesson(s, audio=False), catalogue.lesson(s))
    add_hold(db, held.id, HoldReason.WRONG_RECORDING, None, "t")
    db.add(LessonUnavailability(lesson_id=gone.id, reason=UnavailabilityReason.SOURCE_URL_REUSED))
    db.flush()
    accepted, rejected = check_explicit(db, [fine.id, held.id, unstored.id, gone.id, 999_999_999])
    assert accepted == [fine.id]
    assert dict(rejected) == {
        held.id: "open hold",
        unstored.id: "no stored audio",
        gone.id: "unavailable at source",
        999_999_999: "no such lesson",
    }


def test_jobs_are_ordered_newest_or_shortest(db: Session, catalogue: Catalogue) -> None:
    s = catalogue.series("s")
    old = catalogue.lesson(s, duration_s=100)
    new = catalogue.lesson(s, duration_s=300)
    undated = catalogue.lesson(s, duration_s=200)
    old.recorded_at = datetime(2020, 1, 1, tzinfo=UTC)
    new.published_at = datetime(2024, 1, 1, tzinfo=UTC)
    db.flush()
    lesson_ids = [old.id, new.id, undated.id]
    assert [j.lesson_id for j in jobs_for(db, lesson_ids, Order.NEWEST)] == [new.id, old.id, undated.id]
    assert [j.lesson_id for j in jobs_for(db, lesson_ids, Order.SHORTEST)] == [old.id, undated.id, new.id]


def test_jobs_go_series_by_series(db: Session, catalogue: Catalogue) -> None:
    first, second = catalogue.series("z"), catalogue.series("a")
    late, early, other = catalogue.lesson(second), catalogue.lesson(first), catalogue.lesson(second)
    late.recorded_at = datetime(2024, 1, 1, tzinfo=UTC)
    db.flush()
    jobs = jobs_for(db, [late.id, early.id, other.id], Order.NEWEST)
    assert [j.lesson_id for j in jobs] == [early.id, late.id, other.id]


def test_one_audio_run_at_a_time(db_engine: Engine) -> None:
    with audio_lock(db_engine):
        with pytest.raises(AnotherRunActive):
            with audio_lock(db_engine):
                pass
    with audio_lock(db_engine):
        pass
