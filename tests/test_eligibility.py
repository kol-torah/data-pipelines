"""Stage 4 eligibility and the holds CLI (m1-transcripts-plan.md §4), against the test
database."""

from datetime import UTC, datetime

import pytest
from conftest import Catalogue
from sqlalchemy import select
from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import (
    Diarization,
    HoldReason,
    HoldSource,
    LessonHold,
    LessonUnavailability,
    Stage,
    StageRun,
    StageRunStatus,
    UnavailabilityReason,
)
from data_pipelines.pipelines.audio.holds import HoldError, add_hold, list_holds, resolve_holds
from data_pipelines.pipelines.audio.s04_eligibility import run_eligibility
from data_pipelines.processing.transcription_config import TranscriptionConfig

NOW = datetime(2026, 12, 21, tzinfo=UTC)


def settings(*series: str, **overrides: object) -> AudioSettings:
    config = TranscriptionConfig(model_id="m", beam_size=1)
    values: dict[str, object] = {
        "series": list(series),
        "diarization_model": "d",
        "transcriptions": ["a"],
        "transcription_configs": {"a": config},
    } | overrides
    return AudioSettings.model_validate(values)


def holds_of(db: Session, lesson_id: int) -> list[tuple[HoldReason, bool]]:
    return [
        (h.reason, h.resolved_at is None)
        for h in db.scalars(select(LessonHold).where(LessonHold.lesson_id == lesson_id).order_by(LessonHold.id))
    ]


def test_selects_the_configured_series_with_stored_available_audio(db: Session, catalogue: Catalogue) -> None:
    qa, other = catalogue.series("qa"), catalogue.series("other")
    plain = catalogue.lesson(qa)
    no_audio = catalogue.lesson(qa, audio=False)
    gone = catalogue.lesson(qa)
    db.add(LessonUnavailability(lesson_id=gone.id, reason=UnavailabilityReason.SOURCE_URL_REUSED))
    catalogue.lesson(other)

    report = run_eligibility(db, settings("qa", "missing-series"))
    assert report.selected == [plain.id]
    assert report.eligible == [plain.id]
    assert report.missing_audio == [no_audio.id]
    assert report.unknown_series == ["missing-series"]
    assert report.created == []


def test_lessons_sharing_a_file_are_both_held(db: Session, catalogue: Catalogue) -> None:
    qa, other = catalogue.series("qa"), catalogue.series("other")
    a = catalogue.lesson(qa, content_hash="same")
    b = catalogue.lesson(qa, content_hash="same")
    # Sharing with a lesson outside the launch series still counts, but only the
    # selected lesson is held.
    c = catalogue.lesson(qa, content_hash="other-same")
    d = catalogue.lesson(other, content_hash="other-same")

    report = run_eligibility(db, settings("qa"))
    assert report.eligible == []
    assert holds_of(db, a.id) == [(HoldReason.SHARED_AUDIO, True)]
    assert holds_of(db, b.id) == [(HoldReason.SHARED_AUDIO, True)]
    assert holds_of(db, c.id) == [(HoldReason.SHARED_AUDIO, True)]
    assert holds_of(db, d.id) == []
    note = db.scalars(select(LessonHold.note).where(LessonHold.lesson_id == a.id)).one()
    assert note == f"same stored file as {b.id} (qa)"


def test_lessons_sharing_a_canonical_url_are_held(db: Session, catalogue: Catalogue) -> None:
    qa = catalogue.series("qa")
    a = catalogue.lesson(qa, url="https://media.kcm.fm/wp-uploads/2023/12/x.mp3")
    b = catalogue.lesson(qa, url="https://www.emess.co.il/wp-content/uploads/2023/12/x.mp3")
    run_eligibility(db, settings("qa"))
    assert holds_of(db, a.id) == [(HoldReason.SHARED_URL, True)]
    assert holds_of(db, b.id) == [(HoldReason.SHARED_URL, True)]


def test_a_lesson_superseded_by_a_reused_url_doesnt_hold_its_successor(db: Session, catalogue: Catalogue) -> None:
    qa = catalogue.series("qa")
    url = "https://www.emess.co.il/wp-content/uploads/fixed-name.mp3"
    old = catalogue.lesson(qa, url=url)
    new = catalogue.lesson(qa, url=url)
    db.add(
        LessonUnavailability(
            lesson_id=old.id, reason=UnavailabilityReason.SOURCE_URL_REUSED, superseded_by_id=new.id
        )
    )
    report = run_eligibility(db, settings("qa"))
    assert report.eligible == [new.id]


def test_short_lessons_are_held_by_stored_or_decoded_length(db: Session, catalogue: Catalogue) -> None:
    qa, long_series = catalogue.series("qa"), catalogue.series("long")
    short = catalogue.lesson(qa, duration_s=300)
    fine = catalogue.lesson(qa, duration_s=900)
    decoded_short = catalogue.lesson(qa, duration_s=900)
    run = StageRun(
        lesson_id=decoded_short.id,
        stage=Stage.DIARIZE,
        status=StageRunStatus.OK,
        params={},
        started_at=NOW,
        ended_at=NOW,
        audio_duration_ms=500_000,
        git_sha="x",
        git_dirty=False,
    )
    db.add(run)
    db.flush()
    db.add(
        Diarization(
            lesson_id=decoded_short.id,
            stage_run_id=run.id,
            audio_hash="h",
            result={},
            is_active=True,
        )
    )
    over_override = catalogue.lesson(long_series, duration_s=900)

    report = run_eligibility(db, settings("qa", "long", series_min_duration_s={"long": 1_200}))
    assert holds_of(db, short.id) == [(HoldReason.SHORT, True)]
    assert holds_of(db, decoded_short.id) == [(HoldReason.SHORT, True)]
    assert holds_of(db, over_override.id) == [(HoldReason.SHORT, True)]
    assert report.eligible == [fine.id]


def test_rerunning_creates_nothing_new_and_resolved_holds_stay_resolved(db: Session, catalogue: Catalogue) -> None:
    qa = catalogue.series("qa")
    a = catalogue.lesson(qa, content_hash="same")
    b = catalogue.lesson(qa, content_hash="same")
    assert len(run_eligibility(db, settings("qa")).created) == 2
    assert run_eligibility(db, settings("qa")).created == []

    resolve_holds(db, b.id, "listened, correct broadcast")
    report = run_eligibility(db, settings("qa"))
    assert report.created == []
    assert holds_of(db, b.id) == [(HoldReason.SHARED_AUDIO, False)]
    assert report.eligible == [b.id]
    assert a.id not in report.eligible


def test_an_automatic_hold_whose_cause_is_gone_is_reported_not_resolved(db: Session, catalogue: Catalogue) -> None:
    qa = catalogue.series("qa")
    a = catalogue.lesson(qa, content_hash="same")
    b = catalogue.lesson(qa, content_hash="same")
    run_eligibility(db, settings("qa"))
    assert b.audio_file is not None
    b.audio_file.content_hash = "re-downloaded"
    db.flush()

    report = run_eligibility(db, settings("qa"))
    assert report.stale == sorted([(a.id, HoldReason.SHARED_AUDIO), (b.id, HoldReason.SHARED_AUDIO)])
    assert report.eligible == []


def test_manual_holds_block_and_resolve(db: Session, catalogue: Catalogue) -> None:
    qa = catalogue.series("qa")
    lesson = catalogue.lesson(qa)
    hold = add_hold(db, lesson.id, HoldReason.WRONG_RECORDING, "file dated 22.12.23", "itay")
    assert hold.source == HoldSource.MANUAL
    with pytest.raises(HoldError):
        add_hold(db, lesson.id, HoldReason.WRONG_RECORDING, None, "itay")
    with pytest.raises(HoldError):
        add_hold(db, 999_999_999, HoldReason.OTHER, None, "itay")
    assert run_eligibility(db, settings("qa")).eligible == []

    add_hold(db, lesson.id, HoldReason.NOT_QA, None, "itay")
    resolved = resolve_holds(db, lesson.id, "wrong after all", HoldReason.WRONG_RECORDING)
    assert [h.reason for h in resolved] == [HoldReason.WRONG_RECORDING]
    assert [row.hold.reason for row in list_holds(db, open_only=True, lesson_id=lesson.id)] == [HoldReason.NOT_QA]
    resolve_holds(db, lesson.id, "fine")
    assert run_eligibility(db, settings("qa")).eligible == [lesson.id]
    assert len(list_holds(db, series_slug="qa")) == 2
    with pytest.raises(HoldError):
        resolve_holds(db, lesson.id, "nothing open")


def test_audio_settings_reject_undefined_configuration_names() -> None:
    with pytest.raises(ValueError):
        settings("qa", transcriptions=["a", "nope"])
    with pytest.raises(ValueError):
        settings("qa", transcriptions=["a", "a"])
    with pytest.raises(ValueError):
        settings("qa", transcriptions=[])


def test_named_series_replace_the_configured_ones(db: Session, catalogue: Catalogue) -> None:
    catalogue.lesson(catalogue.series("qa"))
    other = catalogue.lesson(catalogue.series("other"), duration_s=120)
    audio = settings("qa", series_min_duration_s={"other": 60})
    assert run_eligibility(db, audio, ["other"]).eligible == [other.id]
