"""What needs work, and recording what was done (m1-transcripts-plan.md §5.5, §6).

As in discover, the state is the presence of rows: no status column on lessons.

- A lesson **needs diarization** if it has no active diarization made from its current
  file (`audio_hash`), and its latest diarize attempt didn't fail (unless retrying
  failures). Forcing makes every candidate need it.
- A lesson **needs transcription** with configuration C if it has an active, current
  diarization, and no transcript of C made from the current file and that diarization
  (an active one, when the run activates what it makes), and its latest attempt with C
  didn't fail (unless retrying failures). Forcing skips the transcript test, not the
  diarization one.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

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
    Transcript,
)

if TYPE_CHECKING:
    # Type-only: importing it at run time would load pyannote into every user of the
    # state queries.
    from data_pipelines.processing.diarization_result import DiarizationOutput

from data_pipelines.processing.transcript import CheckStatus, WindowedTranscript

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


def check_explicit(session: Session, lesson_ids: list[int]) -> tuple[list[int], list[tuple[int, str]]]:
    """Lessons named on the command line or in a manifest. They may be outside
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
    if order == Order.NEWEST:
        ordering = [func.coalesce(Lesson.recorded_at, Lesson.published_at).desc().nulls_last(), Lesson.id.desc()]
    else:
        ordering = [AudioFile.duration_s, Lesson.id]
    rows = session.execute(
        select(Lesson.id, Series.slug, AudioFile.storage_key, AudioFile.content_hash, AudioFile.duration_s)
        .join(Series, Series.id == Lesson.series_id)
        .join(AudioFile, AudioFile.lesson_id == Lesson.id)
        .where(Lesson.id.in_(lesson_ids))
        .order_by(*ordering)
    )
    return [LessonJob(*row) for row in rows]


def needs_diarization(
    session: Session, jobs: list[LessonJob], *, retry_failed: bool = False, force: bool = False
) -> list[LessonJob]:
    if force:
        return jobs
    ids = [job.lesson_id for job in jobs]
    current = set(
        session.scalars(
            select(Diarization.lesson_id)
            .join(AudioFile, AudioFile.lesson_id == Diarization.lesson_id)
            .where(
                Diarization.lesson_id.in_(ids),
                Diarization.is_active,
                Diarization.audio_hash == AudioFile.content_hash,
            )
        )
    )
    failed = set() if retry_failed else _latest_attempt_failed(session, ids, Stage.DIARIZE)
    return [job for job in jobs if job.lesson_id not in current and job.lesson_id not in failed]


@dataclass(frozen=True)
class TranscriptionJob:
    job: LessonJob
    diarization_id: int


def needs_transcription(
    session: Session,
    jobs: list[LessonJob],
    config_name: str,
    *,
    activate: bool = True,
    retry_failed: bool = False,
    force: bool = False,
) -> list[TranscriptionJob]:
    ids = [job.lesson_id for job in jobs]
    diarized = dict(
        session.execute(
            select(Diarization.lesson_id, Diarization.id)
            .join(AudioFile, AudioFile.lesson_id == Diarization.lesson_id)
            .where(
                Diarization.lesson_id.in_(ids),
                Diarization.is_active,
                Diarization.audio_hash == AudioFile.content_hash,
            )
        ).all()
    )
    candidates = [TranscriptionJob(job, diarized[job.lesson_id]) for job in jobs if job.lesson_id in diarized]
    if force:
        return candidates
    done_query = (
        select(Transcript.lesson_id)
        .join(AudioFile, AudioFile.lesson_id == Transcript.lesson_id)
        .join(Diarization, and_(Diarization.id == Transcript.diarization_id, Diarization.is_active))
        .where(
            Transcript.lesson_id.in_(ids),
            Transcript.config_name == config_name,
            Transcript.audio_hash == AudioFile.content_hash,
        )
    )
    if activate:
        done_query = done_query.where(Transcript.is_active)
    done = set(session.scalars(done_query))
    failed = set() if retry_failed else _latest_attempt_failed(session, ids, Stage.TRANSCRIBE, config_name)
    return [c for c in candidates if c.job.lesson_id not in done and c.job.lesson_id not in failed]


def _latest_attempt_failed(
    session: Session, lesson_ids: list[int], stage: Stage, config_name: str | None = None
) -> set[int]:
    latest_query = select(StageRun.lesson_id, func.max(StageRun.id).label("id")).where(
        StageRun.lesson_id.in_(lesson_ids), StageRun.stage == stage
    )
    if config_name is not None:
        latest_query = latest_query.where(StageRun.config_name == config_name)
    latest = latest_query.group_by(StageRun.lesson_id).subquery()
    return set(
        session.scalars(
            select(StageRun.lesson_id)
            .join(latest, and_(latest.c.id == StageRun.id))
            .where(StageRun.status == StageRunStatus.FAILED)
        )
    )


def record_diarization(
    session: Session, job: LessonJob, output: "DiarizationOutput", attempt: Attempt
) -> Diarization:
    """A successful attempt: its stage run, and the diarization, made active. Committed."""
    run = _stage_run(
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
        model_id=output.model_id,
        params=output.params.model_dump(mode="json"),
        result=output.model_dump(mode="json"),
        is_active=True,
    )
    session.add(row)
    session.commit()
    return row


def record_transcript(
    session: Session,
    work: TranscriptionJob,
    transcript: WindowedTranscript,
    status: CheckStatus,
    attempt: Attempt,
    *,
    activate: bool,
) -> Transcript:
    """A successful attempt (whatever its check status): its stage run, and the
    transcript, made active if `activate`. Committed."""
    params = transcript.config.model_dump(mode="json")
    run = _stage_run(
        work.job.lesson_id,
        Stage.TRANSCRIBE,
        transcript.config_name,
        StageRunStatus.OK,
        params,
        attempt,
        transcript.decoded_duration_ms,
        None,
    )
    session.add(run)
    session.flush()
    if activate:
        session.execute(
            update(Transcript)
            .where(Transcript.lesson_id == work.job.lesson_id, Transcript.is_active)
            .values(is_active=False)
        )
    row = Transcript(
        lesson_id=work.job.lesson_id,
        stage_run_id=run.id,
        diarization_id=work.diarization_id,
        audio_hash=work.job.content_hash,
        config_name=transcript.config_name,
        model_id=transcript.config.model_id,
        params=params,
        result=transcript.model_dump(mode="json"),
        check_status=status,
        is_active=activate,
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
        _stage_run(lesson_id, stage, config_name, StageRunStatus.FAILED, params, attempt, audio_duration_ms, error)
    )
    session.commit()


def _stage_run(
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
