"""What needs diarization, recording attempts, the run lock and the pass loop
(m1-transcripts-plan.md §5.5, §6)."""

from datetime import UTC, datetime
from pathlib import Path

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
    UnavailabilityReason,
)
from data_pipelines.pipelines.audio.holds import add_hold
from data_pipelines.pipelines.audio.manifest import load_manifest
from data_pipelines.pipelines.audio.passes import MAX_CONSECUTIVE_FAILURES, run_pass
from data_pipelines.pipelines.audio.state import (
    AnotherRunActive,
    Attempt,
    LessonJob,
    Order,
    audio_lock,
    check_explicit,
    jobs_for,
    needs_diarization,
    record_diarization,
    record_failure,
)
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams, SpeakerEmbedding
from data_pipelines.processing.turns import DiarizationTurn

ATTEMPT = Attempt(datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 21, 0, 5, tzinfo=UTC), "abc", False)


def output(duration_ms: int = 600_000) -> DiarizationOutput:
    return DiarizationOutput(
        turns=[DiarizationTurn(start_ms=0, end_ms=1_000, speaker="SPEAKER_00")],
        embeddings=[SpeakerEmbedding(speaker="SPEAKER_00", vector=[0.5, -0.5]), SpeakerEmbedding(speaker="X", vector=None)],
        decoded_duration_ms=duration_ms,
        model_id="d",
        params=DiarizationParams(model_id="d"),
        elapsed_s=1.0,
        device="cpu",
    )


def job(db: Session, lesson: Lesson) -> LessonJob:
    return jobs_for(db, [lesson.id], Order.NEWEST)[0]


def ids(jobs: list[LessonJob]) -> list[int]:
    return [j.lesson_id for j in jobs]


def fail(db: Session, lesson: Lesson) -> None:
    # record_failure rolls back whatever the failed attempt left in the session, which
    # in a test would include the uncommitted catalogue rows.
    db.commit()
    record_failure(db, lesson.id, Stage.DIARIZE, None, {"model_id": "d"}, ATTEMPT, None, "boom")


def test_a_diarized_lesson_no_longer_needs_it(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    assert ids(needs_diarization(db, [job(db, lesson)])) == [lesson.id]
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    assert needs_diarization(db, [job(db, lesson)]) == []
    assert ids(needs_diarization(db, [job(db, lesson)], force=True)) == [lesson.id]


def test_a_changed_file_makes_the_diarization_stale(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    assert lesson.audio_file is not None
    lesson.audio_file.content_hash = "new file"
    db.flush()
    assert ids(needs_diarization(db, [job(db, lesson)])) == [lesson.id]


def test_a_failed_lesson_waits_for_retry_failed(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    fail(db, lesson)
    assert needs_diarization(db, [job(db, lesson)]) == []
    assert ids(needs_diarization(db, [job(db, lesson)], retry_failed=True)) == [lesson.id]
    run = db.scalars(select(StageRun).where(StageRun.lesson_id == lesson.id)).one()
    assert (run.status, run.error, run.stage) == (StageRunStatus.FAILED, "boom", Stage.DIARIZE)


def test_rediarizing_moves_the_active_row_and_keeps_the_old(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    first = record_diarization(db, job(db, lesson), output(), ATTEMPT)
    second = record_diarization(db, job(db, lesson), output(), ATTEMPT)
    rows = {row.id: row.is_active for row in db.scalars(select(Diarization).where(Diarization.lesson_id == lesson.id))}
    assert rows == {first.id: False, second.id: True}
    stored = DiarizationOutput.model_validate(second.result)
    assert stored.embeddings[1].vector is None
    run = db.get(StageRun, second.stage_run_id)
    assert run is not None and run.audio_duration_ms == 600_000 and run.status == StageRunStatus.OK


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
    assert ids(jobs_for(db, lesson_ids, Order.NEWEST)) == [new.id, old.id, undated.id]
    assert ids(jobs_for(db, lesson_ids, Order.SHORTEST)) == [old.id, undated.id, new.id]


def test_one_audio_run_at_a_time(db_engine: Engine) -> None:
    with audio_lock(db_engine):
        with pytest.raises(AnotherRunActive):
            with audio_lock(db_engine):
                pass
    with audio_lock(db_engine):
        pass


def _jobs(n: int) -> list[LessonJob]:
    return [LessonJob(i, "s", f"k{i}", f"h{i}", 60.0) for i in range(n)]


def test_a_pass_records_failures_and_goes_on() -> None:
    failed: list[int] = []

    def process(j: LessonJob) -> None:
        if j.lesson_id % 2:
            raise RuntimeError("odd")

    summary = run_pass("t", _jobs(10), process, lambda j, e: failed.append(j.lesson_id), quiet=True)
    assert (summary.done, summary.failed, summary.aborted) == (5, 5, False)
    assert failed == [1, 3, 5, 7, 9]


def test_a_pass_stops_after_five_failures_in_a_row() -> None:
    seen: list[int] = []

    def process(j: LessonJob) -> None:
        seen.append(j.lesson_id)
        if j.lesson_id >= 2:
            raise RuntimeError("GPU gone")

    summary = run_pass("t", _jobs(20), process, lambda j, e: None, quiet=True)
    assert summary.aborted
    assert seen == list(range(2 + MAX_CONSECUTIVE_FAILURES))


def test_manifest(tmp_path: Path) -> None:
    path = tmp_path / "m.toml"
    path.write_text('[[episode]]\nlesson = 1886\nreason = "long"\n\n[[episode]]\nlesson = 2210\nreason = "drift"\n')
    assert load_manifest(path).lesson_ids == [1886, 2210]


# ---- transcription ----

from data_pipelines.db import Transcript  # noqa: E402
from data_pipelines.pipelines.audio.state import TranscriptionJob, needs_transcription, record_transcript  # noqa: E402
from data_pipelines.processing.transcript import CheckStatus, WindowedTranscript  # noqa: E402
from data_pipelines.processing.transcription_config import TranscriptionConfig  # noqa: E402


def windowed(config_name: str = "turbo") -> WindowedTranscript:
    return WindowedTranscript(
        config_name=config_name,
        config=TranscriptionConfig(model_id="m", beam_size=1),
        windows=[],
        segments=[],
        window_checks=[],
        clip_checks=[],
        decoded_duration_ms=600_000,
        elapsed_s=1.0,
        device="cpu",
    )


def transcribe(db: Session, work: TranscriptionJob, config_name: str = "turbo", activate: bool = True) -> Transcript:
    return record_transcript(db, work, windowed(config_name), CheckStatus.PASSED, ATTEMPT, activate=activate)


def active_config(db: Session, lesson: Lesson) -> str | None:
    return db.scalars(select(Transcript.config_name).where(Transcript.lesson_id == lesson.id, Transcript.is_active)).one_or_none()


def test_transcription_needs_an_active_current_diarization(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert needs_transcription(db, [job(db, lesson)], "turbo", force=True) == []
    diarization = record_diarization(db, job(db, lesson), output(), ATTEMPT)
    [work] = needs_transcription(db, [job(db, lesson)], "turbo")
    assert work.diarization_id == diarization.id


def test_a_transcribed_lesson_no_longer_needs_it_until_rediarized(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    [work] = needs_transcription(db, [job(db, lesson)], "turbo")
    transcribe(db, work)
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert len(needs_transcription(db, [job(db, lesson)], "turbo", force=True)) == 1
    # Another configuration still needs it.
    assert len(needs_transcription(db, [job(db, lesson)], "large")) == 1
    # A new diarization makes the transcript stale.
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    assert len(needs_transcription(db, [job(db, lesson)], "turbo")) == 1


def test_no_activate_never_changes_the_active_transcript(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    [work] = needs_transcription(db, [job(db, lesson)], "turbo")
    transcribe(db, work, "turbo")
    [compare] = needs_transcription(db, [job(db, lesson)], "large", activate=False)
    transcribe(db, compare, "large", activate=False)
    assert active_config(db, lesson) == "turbo"
    # Done for comparison: an inactive transcript of that configuration is enough.
    assert needs_transcription(db, [job(db, lesson)], "large", activate=False) == []
    # Activating a configuration makes a new, active row.
    [chosen] = needs_transcription(db, [job(db, lesson)], "large")
    transcribe(db, chosen, "large")
    assert active_config(db, lesson) == "large"
    assert len(db.scalars(select(Transcript).where(Transcript.lesson_id == lesson.id)).all()) == 3


def test_a_failed_transcription_waits_for_retry_failed_per_configuration(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    db.commit()
    record_failure(db, lesson.id, Stage.TRANSCRIBE, "turbo", {}, ATTEMPT, None, "boom")
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert len(needs_transcription(db, [job(db, lesson)], "turbo", retry_failed=True)) == 1
    assert len(needs_transcription(db, [job(db, lesson)], "large")) == 1
