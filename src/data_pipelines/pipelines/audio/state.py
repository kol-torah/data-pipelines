"""What needs work, and recording what was done (documents/pipelines/audio.md).

As in discover, the state is the presence of rows: no status column on lessons.

- A lesson **needs diarization** if it has no active diarization made from its current
  file (`audio_hash`).
- It **needs transcription** with a configuration if nothing it said was made from that
  file and the active diarization.

A step whose latest attempt failed is left alone, unless retrying failures.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Engine, and_, exists, func, select, text, update
from sqlalchemy.orm import Session

from data_pipelines.db import (
    AudioFile,
    Diarization,
    Lesson,
    LessonHold,
    LessonUnavailability,
    Series,
    Stage,
    StageRun,
    StageRunStatus,
    Transcription,
)
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcript import RawTranscription

# pg_try_advisory_lock key for "an audio pass is running": one pass at a time, since two
# would compete for the GPU and could diarize the same lesson twice.
_AUDIO_LOCK_KEY = 0x6B74_6175_6469_6F  # "ktaudio"


class Order(StrEnum):
    NEWEST = "newest"
    SHORTEST = "shortest"


@dataclass(frozen=True)
class LessonJob:
    lesson_id: int
    series_slug: str
    storage_key: str
    content_hash: str
    # Stored length: for ordering and progress only, never for timing.
    duration_s: float


@dataclass(frozen=True)
class LessonWork:
    """The steps a lesson still needs."""

    job: LessonJob
    diarize: bool
    # Names of transcription configurations.
    transcribe: tuple[str, ...]


@dataclass(frozen=True)
class Attempt:
    """When an attempt ran, and from which code."""

    started_at: datetime
    ended_at: datetime
    git_sha: str
    git_dirty: bool


class AnotherRunActive(Exception):
    pass


@contextmanager
def audio_lock(engine: Engine) -> Iterator[None]:
    """Hold the audio pass lock for the duration, on a connection of its own."""
    with engine.connect() as connection:
        if not connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": _AUDIO_LOCK_KEY}).scalar():
            raise AnotherRunActive("another audio run is in progress")
        try:
            yield
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _AUDIO_LOCK_KEY})


def audio_lock_held(session: Session) -> bool:
    """Whether some connection holds the audio pass lock: a run is alive. Read from
    pg_locks, never by trying the lock, which could refuse a run starting that moment.
    A bigint advisory key appears there split into classid (high half) and objid."""
    return bool(
        session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted"
                " AND classid = :high AND objid = :low AND objsubid = 1"
                # Advisory locks belong to a database; pg_locks lists the cluster's.
                " AND database = (SELECT oid FROM pg_database WHERE datname = current_database()))"
            ),
            {"high": _AUDIO_LOCK_KEY >> 32, "low": _AUDIO_LOCK_KEY & 0xFFFF_FFFF},
        ).scalar()
    )


def check_explicit(session: Session, lesson_ids: list[int]) -> tuple[list[int], list[tuple[int, str]]]:
    """Lessons named on the command line. They may be outside
    `[audio] series` (lesson 13 is Ariel), but never held, unavailable or without audio.
    Returns (accepted, [(rejected, why)])."""
    rows = {
        lesson_id: (has_audio, unavailable, held)
        for lesson_id, has_audio, unavailable, held in session.execute(
            select(
                Lesson.id,
                exists().where(AudioFile.lesson_id == Lesson.id),
                exists().where(LessonUnavailability.lesson_id == Lesson.id),
                exists().where(LessonHold.lesson_id == Lesson.id, LessonHold.resolved_at.is_(None)),
            ).where(Lesson.id.in_(lesson_ids))
        )
    }
    accepted: list[int] = []
    rejected: list[tuple[int, str]] = []
    for lesson_id in lesson_ids:
        if lesson_id not in rows:
            rejected.append((lesson_id, "no such lesson"))
            continue
        has_audio, unavailable, held = rows[lesson_id]
        if not has_audio:
            rejected.append((lesson_id, "no stored audio"))
        elif unavailable:
            rejected.append((lesson_id, "unavailable at source"))
        elif held:
            rejected.append((lesson_id, "open hold"))
        else:
            accepted.append(lesson_id)
    return accepted, rejected


def jobs_for(session: Session, lesson_ids: list[int], order: Order) -> list[LessonJob]:
    """Series by series, by series id, and in `order` within each: the same every time."""
    if order == Order.NEWEST:
        ordering = [func.coalesce(Lesson.recorded_at, Lesson.published_at).desc().nulls_last(), Lesson.id.desc()]
    else:
        ordering = [AudioFile.duration_s, Lesson.id]
    rows = session.execute(
        select(Lesson.id, Series.slug, AudioFile.storage_key, AudioFile.content_hash, AudioFile.duration_s)
        .join(Series, Series.id == Lesson.series_id)
        .join(AudioFile, AudioFile.lesson_id == Lesson.id)
        .where(Lesson.id.in_(lesson_ids))
        .order_by(Series.id, *ordering)
    )
    return [LessonJob(*row) for row in rows]


def work_for(
    session: Session, jobs: list[LessonJob], config_names: Sequence[str], *, retry_failed: bool = False
) -> list[LessonWork]:
    """What each lesson still needs; lessons that need nothing are left out."""
    ids = [job.lesson_id for job in jobs]
    diarized = set(
        session.scalars(
            select(Diarization.lesson_id)
            .join(AudioFile, AudioFile.lesson_id == Diarization.lesson_id)
            .where(Diarization.lesson_id.in_(ids), Diarization.is_active, Diarization.audio_hash == AudioFile.content_hash)
        )
    )
    transcribed = {
        (lesson_id, config_name)
        for lesson_id, config_name in session.execute(
            select(Transcription.lesson_id, Transcription.config_name)
            .join(AudioFile, AudioFile.lesson_id == Transcription.lesson_id)
            .join(Diarization, and_(Diarization.id == Transcription.diarization_id, Diarization.is_active))
            .where(Transcription.lesson_id.in_(ids), Transcription.audio_hash == AudioFile.content_hash)
        )
    }
    failed = set() if retry_failed else _failed_last(session, ids)
    work = []
    for job in jobs:
        diarize = job.lesson_id not in diarized
        if diarize and (job.lesson_id, None) in failed:
            continue
        missing = tuple(
            name
            for name in config_names
            # A new diarization makes every transcription stale.
            if diarize or not {(job.lesson_id, name)} & (transcribed | failed)
        )
        if diarize or missing:
            work.append(LessonWork(job, diarize, missing))
    return work


def _failed_last(session: Session, lesson_ids: list[int]) -> set[tuple[int, str | None]]:
    """(lesson, configuration) whose last attempt failed; no configuration: diarization."""
    latest = (
        select(func.max(StageRun.id).label("id"))
        .where(StageRun.lesson_id.in_(lesson_ids))
        .group_by(StageRun.lesson_id, StageRun.stage, StageRun.config_name)
        .subquery()
    )
    rows = session.execute(
        select(StageRun.lesson_id, StageRun.config_name)
        .join(latest, latest.c.id == StageRun.id)
        .where(StageRun.status == StageRunStatus.FAILED)
    )
    return {(lesson_id, config_name) for lesson_id, config_name in rows}


def current_diarization(session: Session, lesson_id: int) -> Diarization | None:
    """The active one, if it was made from the lesson's current file."""
    return session.scalar(
        select(Diarization)
        .join(AudioFile, AudioFile.lesson_id == Diarization.lesson_id)
        .where(Diarization.lesson_id == lesson_id, Diarization.is_active, Diarization.audio_hash == AudioFile.content_hash)
    )


def current_transcription(session: Session, diarization: Diarization, config_name: str) -> Transcription | None:
    """The latest by this configuration made from this diarization, which is a current one."""
    return session.scalar(
        select(Transcription)
        .where(
            Transcription.diarization_id == diarization.id,
            Transcription.audio_hash == diarization.audio_hash,
            Transcription.config_name == config_name,
        )
        .order_by(Transcription.id.desc())
        .limit(1)
    )


def record_diarization(
    session: Session, job: LessonJob, output: DiarizationOutput, attempt: Attempt
) -> Diarization:
    """A successful attempt: its stage run, and the diarization, made active. Committed."""
    run = stage_run(
        job.lesson_id,
        Stage.DIARIZE,
        None,
        StageRunStatus.OK,
        output.params.model_dump(mode="json"),
        attempt,
        output.decoded_duration_ms,
        None,
    )
    session.add(run)
    session.flush()
    session.execute(
        update(Diarization)
        .where(Diarization.lesson_id == job.lesson_id, Diarization.is_active)
        .values(is_active=False)
    )
    row = Diarization(
        lesson_id=job.lesson_id,
        stage_run_id=run.id,
        audio_hash=job.content_hash,
        result=output.model_dump(mode="json"),
        is_active=True,
    )
    session.add(row)
    session.commit()
    return row


def record_transcription(
    session: Session, job: LessonJob, diarization_id: int, raw: RawTranscription, attempt: Attempt
) -> Transcription:
    """A successful attempt: its stage run, and what the model said. Committed."""
    run = stage_run(
        job.lesson_id,
        Stage.TRANSCRIBE,
        raw.config_name,
        StageRunStatus.OK,
        raw.config.model_dump(mode="json"),
        attempt,
        raw.decoded_duration_ms,
        None,
    )
    session.add(run)
    session.flush()
    row = Transcription(
        lesson_id=job.lesson_id,
        stage_run_id=run.id,
        diarization_id=diarization_id,
        audio_hash=job.content_hash,
        config_name=raw.config_name,
        result=raw.model_dump(mode="json"),
    )
    session.add(row)
    session.commit()
    return row


def record_failure(
    session: Session,
    lesson_id: int,
    stage: Stage,
    config_name: str | None,
    # dict: a params model already dumped to JSON, as it goes into the column.
    params: dict[str, object],
    attempt: Attempt,
    audio_duration_ms: int | None,
    error: str,
) -> None:
    session.rollback()
    session.add(
        stage_run(lesson_id, stage, config_name, StageRunStatus.FAILED, params, attempt, audio_duration_ms, error)
    )
    session.commit()


def stage_run(
    lesson_id: int,
    stage: Stage,
    config_name: str | None,
    status: StageRunStatus,
    params: dict[str, object],
    attempt: Attempt,
    audio_duration_ms: int | None,
    error: str | None,
) -> StageRun:
    return StageRun(
        lesson_id=lesson_id,
        stage=stage,
        config_name=config_name,
        status=status,
        params=params,
        started_at=attempt.started_at,
        ended_at=attempt.ended_at,
        audio_duration_ms=audio_duration_ms,
        git_sha=attempt.git_sha,
        git_dirty=attempt.git_dirty,
        error=error,
    )
