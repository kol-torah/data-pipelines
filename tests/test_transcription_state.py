"""The effort loop in the database: what needs transcription and post-processing, and what
is recorded (m1-transcripts-plan.md §5.6)."""

import pytest
from conftest import Catalogue
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_audio_state import ATTEMPT, job, output

from data_pipelines.db import EffortRequest, Lesson, Stage, StageRun, Transcript, Transcription
from data_pipelines.pipelines.audio.state import record_diarization, record_failure
from data_pipelines.pipelines.audio.transcription_state import (
    PostprocessJob,
    PostprocessParams,
    TranscriptionJob,
    load_raw,
    needs_postprocessing,
    needs_transcription,
    record_postprocessed,
    record_transcription,
    requested_sections,
)
from data_pipelines.processing.postprocess import postprocess
from data_pipelines.processing.transcript import (
    CheckStatus,
    RawSection,
    RawSegment,
    RawTranscription,
    SectionKind,
    WindowedTranscript,
)
from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window

T = CheckThresholds()
EFFORTS = ["turbo", "large", "huge"]
GOOD = "השואל שואל אם מותר להדליק נרות חנוכה אחרי השקיעה ביום שישי"
LOOP = "אה, " * 30


def raw(config_name: str, effort: int, text: str) -> RawTranscription:
    """One 20 s window, spoken throughout."""
    return RawTranscription(
        config_name=config_name,
        config=TranscriptionConfig(model_id=config_name, beam_size=1),
        effort=effort,
        windows=[Window(index=0, start_ms=0, end_ms=20_000, source="diarization", speakers=["A"])] if effort == 1 else [],
        sections=[
            RawSection(kind=SectionKind.WINDOW, start_ms=0, end_ms=20_000, segments=[RawSegment(0, 20_000, text)])
        ],
        decoded_duration_ms=20_000,
        elapsed_s=1.0,
        device="cpu",
    )


@pytest.fixture
def lesson(db: Session, catalogue: Catalogue) -> Lesson:
    lesson = catalogue.lesson(catalogue.series("s"))
    turns = [DiarizationTurn(start_ms=0, end_ms=20_000, speaker="A")]
    record_diarization(db, job(db, lesson), output().model_copy(update={"turns": turns}), ATTEMPT)
    return lesson


def transcribe(db: Session, lesson: Lesson, text: str, config_name: str = "turbo") -> None:
    [work] = needs_transcription(db, [job(db, lesson)], config_name)
    record_transcription(db, work, raw(config_name, 1, text), ATTEMPT)


def pending(db: Session, lesson: Lesson, efforts: list[str] = EFFORTS, **options: bool) -> list[PostprocessJob]:
    return needs_postprocessing(db, [job(db, lesson)], efforts, **options)


def run_postprocess(
    db: Session, lesson: Lesson, efforts: list[str] = EFFORTS, *, activate: bool = True, force: bool = False
) -> Transcript | None:
    [work] = pending(db, lesson, efforts, activate=activate, force=force)
    whole, retries, turns = load_raw(db, work)
    done = postprocess(whole, retries, turns, T, max_effort=work.max_effort)
    params = PostprocessParams(thresholds=T, max_effort=work.max_effort)
    return record_postprocessed(db, work, done, params, ATTEMPT, activate=activate)


def asked(db: Session, lesson: Lesson, effort: int, **options: bool) -> list[TranscriptionJob]:
    return requested_sections(db, [job(db, lesson)], EFFORTS, effort, **options)


def answer(db: Session, lesson: Lesson, effort: int, text: str) -> None:
    [work] = asked(db, lesson, effort)
    record_transcription(db, work, raw(EFFORTS[effort - 1], effort, text), ATTEMPT)


def fail(db: Session, lesson: Lesson, config_name: str) -> None:
    db.commit()  # record_failure rolls back, which would take the catalogue with it
    record_failure(db, lesson.id, Stage.TRANSCRIBE, config_name, {}, ATTEMPT, None, "boom")


def active(db: Session, lesson: Lesson) -> Transcript | None:
    return db.scalars(select(Transcript).where(Transcript.lesson_id == lesson.id, Transcript.is_active)).one_or_none()


def text_of(row: Transcript | None) -> str:
    assert row is not None
    return " ".join(s.text for s in WindowedTranscript.model_validate(row.result).segments)


def test_transcription_needs_an_active_current_diarization(db: Session, catalogue: Catalogue) -> None:
    lesson = catalogue.lesson(catalogue.series("s"))
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert needs_transcription(db, [job(db, lesson)], "turbo", force=True) == []
    diarization = record_diarization(db, job(db, lesson), output(), ATTEMPT)
    [work] = needs_transcription(db, [job(db, lesson)], "turbo")
    assert (work.diarization_id, work.whole_id) == (diarization.id, None)


def test_a_transcribed_lesson_no_longer_needs_it_until_rediarized(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, GOOD)
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert len(needs_transcription(db, [job(db, lesson)], "turbo", force=True)) == 1
    # Another configuration still needs it.
    assert len(needs_transcription(db, [job(db, lesson)], "large")) == 1
    # A new diarization makes the transcription stale, and there is nothing to post-process.
    record_diarization(db, job(db, lesson), output(), ATTEMPT)
    assert len(needs_transcription(db, [job(db, lesson)], "turbo")) == 1
    assert pending(db, lesson) == []


def test_a_failed_transcription_waits_for_retry_failed_per_configuration(db: Session, lesson: Lesson) -> None:
    fail(db, lesson, "turbo")
    assert needs_transcription(db, [job(db, lesson)], "turbo") == []
    assert len(needs_transcription(db, [job(db, lesson)], "turbo", retry_failed=True)) == 1
    assert len(needs_transcription(db, [job(db, lesson)], "large")) == 1


def test_a_good_transcription_is_finished_in_one_round(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, GOOD)
    row = run_postprocess(db, lesson)
    assert row is not None and row.is_active and row.check_status == CheckStatus.PASSED
    assert row.transcription_id == db.scalars(select(Transcription.id)).one()
    run = db.get(StageRun, row.stage_run_id)
    assert run is not None and run.stage == Stage.POSTPROCESS
    assert pending(db, lesson) == [] and asked(db, lesson, 2) == []


def test_a_bad_section_climbs_one_effort_at_a_time(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, LOOP)
    assert run_postprocess(db, lesson) is None  # no transcript while something is waiting
    assert pending(db, lesson) == []
    [work] = asked(db, lesson, 2)
    assert asked(db, lesson, 3) == []
    assert [(r.kind, r.start_ms, r.end_ms, r.reason) for r in work.requests] == [("window", 0, 20_000, "repetition")]
    assert work.job.duration_s == 20  # the audio to do, not the lesson's

    answer(db, lesson, 2, LOOP)
    assert run_postprocess(db, lesson) is None
    assert asked(db, lesson, 2) == [] and len(asked(db, lesson, 3)) == 1

    answer(db, lesson, 3, GOOD)
    row = run_postprocess(db, lesson)
    assert text_of(row) == GOOD
    assert row is not None and row.check_status == CheckStatus.PASSED
    [check] = WindowedTranscript.model_validate(row.result).window_checks
    assert (check.retried_with, check.resolved) == ("huge", True)
    # Everything said is kept, and every request says which run answered it.
    assert db.scalars(select(Transcription.effort).order_by(Transcription.id)).all() == [1, 2, 3]
    assert None not in db.scalars(select(EffortRequest.done_run_id)).all()


def test_the_first_effort_that_passes_is_the_last_asked_for(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, LOOP)
    run_postprocess(db, lesson)
    answer(db, lesson, 2, GOOD)
    assert text_of(run_postprocess(db, lesson)) == GOOD
    assert asked(db, lesson, 3) == []


def test_after_the_last_effort_the_section_stays_marked(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, LOOP)
    run_postprocess(db, lesson)
    for effort in (2, 3):
        answer(db, lesson, effort, LOOP)
        row = run_postprocess(db, lesson)
    assert row is not None and row.check_status == CheckStatus.FLAGGED
    assert pending(db, lesson) == []


def test_an_effort_that_errors_is_not_waited_for(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, LOOP)
    run_postprocess(db, lesson)
    fail(db, lesson, "large")
    assert asked(db, lesson, 2) == []
    row = run_postprocess(db, lesson)
    assert row is not None and row.check_status == CheckStatus.FLAGGED
    assert pending(db, lesson) == []
    # Its request is still there for --retry-failed, and the answer makes a new transcript.
    [work] = asked(db, lesson, 2, retry_failed=True)
    record_transcription(db, work, raw("large", 2, GOOD), ATTEMPT)
    assert text_of(run_postprocess(db, lesson)) == GOOD


def test_rebuilding_changes_nothing_when_nothing_changed(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, GOOD)
    first = run_postprocess(db, lesson)
    assert pending(db, lesson) == []
    assert run_postprocess(db, lesson, force=True) is None
    assert active(db, lesson) is first


def test_a_level_added_later_is_asked_for_only_where_needed(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, LOOP)
    assert run_postprocess(db, lesson, ["turbo"]) is not None  # one level: marked, and done
    assert run_postprocess(db, lesson, ["turbo", "large"], force=True) is None
    assert len(requested_sections(db, [job(db, lesson)], ["turbo", "large"], 2)) == 1
    old = active(db, lesson)
    assert old is not None and old.check_status == CheckStatus.FLAGGED  # stays until the new one is ready


def test_no_activate_never_changes_the_active_transcript(db: Session, lesson: Lesson) -> None:
    transcribe(db, lesson, GOOD)
    chosen = run_postprocess(db, lesson)
    transcribe(db, lesson, GOOD + " אחרת", "large")
    compared = run_postprocess(db, lesson, ["large", "huge"], activate=False)
    assert compared is not None and not compared.is_active
    assert active(db, lesson) is chosen
    assert pending(db, lesson, ["large", "huge"], activate=False) == []
    # Choosing it afterwards needs no model, only post-processing.
    assert needs_transcription(db, [job(db, lesson)], "large") == []
    now_active = run_postprocess(db, lesson, ["large", "huge"])
    assert now_active is not None and active(db, lesson) is now_active
