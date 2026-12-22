"""What transcription and post-processing have to do, and recording what they did
(m1-transcripts-plan.md §5.6). As in state.py, the state is the presence of rows.

- A lesson **needs transcription** with configuration C if it has an active, current
  diarization and no effort 1 transcription of C made from it.
- **Open requests** of that transcription are sections waiting for a higher effort.
- It **needs post-processing** when nothing is waiting and there is no transcript newer
  than the last thing a model said.

A level whose last attempt ended in an error is not waited for (unless retrying
failures): the lesson is finished without it, and its requests stay open.
"""

from collections import defaultdict
from dataclasses import dataclass, replace

from pydantic import BaseModel
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from data_pipelines.db import (
    AudioFile,
    Diarization,
    EffortRequest,
    Stage,
    StageRun,
    StageRunStatus,
    Transcript,
    Transcription,
)
from data_pipelines.pipelines.audio.state import Attempt, LessonJob, latest_attempt_failed, stage_run
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.postprocess import Postprocessed
from data_pipelines.processing.transcript import RawTranscription, SectionKind, SectionRequest
from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.turns import DiarizationTurn


@dataclass(frozen=True)
class TranscriptionJob:
    """A whole lesson, or the sections of one asked for at a higher effort."""

    job: LessonJob
    diarization_id: int
    # Null for a whole lesson.
    whole_id: int | None = None
    requests: tuple[SectionRequest, ...] = ()
    request_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class PostprocessJob:
    job: LessonJob
    diarization_id: int
    whole_id: int
    base_run_id: int
    # The last run whose output goes into the transcript.
    last_run_id: int
    # The highest effort that can be asked for, and whether a failed attempt lowered it.
    max_effort: int
    capped: bool


class PostprocessParams(BaseModel):
    """`stage_runs.params` of post-processing."""

    thresholds: CheckThresholds
    max_effort: int


@dataclass(frozen=True)
class _Whole:
    id: int
    run_id: int
    diarization_id: int


def needs_transcription(
    session: Session,
    jobs: list[LessonJob],
    config_name: str,
    *,
    retry_failed: bool = False,
    force: bool = False,
) -> list[TranscriptionJob]:
    ids = [job.lesson_id for job in jobs]
    diarized = {
        lesson_id: diarization_id
        for lesson_id, diarization_id in session.execute(
            select(Diarization.lesson_id, Diarization.id)
            .join(AudioFile, AudioFile.lesson_id == Diarization.lesson_id)
            .where(
                Diarization.lesson_id.in_(ids),
                Diarization.is_active,
                Diarization.audio_hash == AudioFile.content_hash,
            )
        )
    }
    candidates = [TranscriptionJob(job, diarized[job.lesson_id]) for job in jobs if job.lesson_id in diarized]
    if force:
        return candidates
    done = set(_current_wholes(session, ids, config_name))
    failed = set() if retry_failed else latest_attempt_failed(session, ids, Stage.TRANSCRIBE, config_name)
    return [c for c in candidates if c.job.lesson_id not in done and c.job.lesson_id not in failed]


def requested_sections(
    session: Session, jobs: list[LessonJob], efforts: list[str], effort: int, *, retry_failed: bool = False
) -> list[TranscriptionJob]:
    """Lessons with open requests at this effort. `efforts` are the configurations by
    effort, the first being the one whole lessons were done with."""
    wholes = _current_wholes(session, [job.lesson_id for job in jobs], efforts[0])
    rows: dict[int, list[EffortRequest]] = defaultdict(list)
    for row in _open_requests(session, wholes):
        if row.effort == effort:
            rows[row.lesson_id].append(row)
    failed = {} if retry_failed else _failed_efforts(session, wholes, efforts)
    return [
        TranscriptionJob(
            # Progress counts the audio that is transcribed, not the lesson it is from.
            replace(job, duration_s=sum(r.end_ms - r.start_ms for r in asked) / 1000),
            wholes[job.lesson_id].diarization_id,
            wholes[job.lesson_id].id,
            tuple(
                SectionRequest.model_validate(
                    {"kind": r.kind, "start_ms": r.start_ms, "end_ms": r.end_ms, "effort": r.effort, "reason": r.reason}
                )
                for r in asked
            ),
            tuple(r.id for r in asked),
        )
        for job in jobs
        if (asked := rows.get(job.lesson_id)) and effort not in failed.get(job.lesson_id, set())
    ]


def needs_postprocessing(
    session: Session,
    jobs: list[LessonJob],
    efforts: list[str],
    *,
    activate: bool = True,
    retry_failed: bool = False,
    force: bool = False,
) -> list[PostprocessJob]:
    wholes = _current_wholes(session, [job.lesson_id for job in jobs], efforts[0])
    whole_ids = [w.id for w in wholes.values()]
    last_raw = {
        whole_id: run_id
        for whole_id, run_id in session.execute(
            select(Transcription.whole_id, func.max(Transcription.stage_run_id))
            .where(Transcription.whole_id.in_(whole_ids))
            .group_by(Transcription.whole_id)
        )
    }
    transcripts = select(Transcript.transcription_id, func.max(Transcript.stage_run_id)).where(
        Transcript.transcription_id.in_(whole_ids)
    )
    if activate:
        transcripts = transcripts.where(Transcript.is_active)
    last_transcript = {
        whole_id: run_id for whole_id, run_id in session.execute(transcripts.group_by(Transcript.transcription_id))
    }
    waiting: dict[int, set[int]] = defaultdict(set)
    for request in _open_requests(session, wholes):
        waiting[request.lesson_id].add(request.effort)
    failed = _failed_efforts(session, wholes, efforts)

    work = []
    for job in jobs:
        whole = wholes.get(job.lesson_id)
        if whole is None:
            continue
        failed_here = failed.get(job.lesson_id, set())
        given_up = set() if retry_failed else failed_here
        last_run = max(whole.run_id, last_raw.get(whole.id, 0))
        if not force and (waiting[job.lesson_id] - given_up or last_transcript.get(whole.id, 0) > last_run):
            continue
        max_effort = min(failed_here) - 1 if failed_here else len(efforts)
        work.append(
            PostprocessJob(
                job, whole.diarization_id, whole.id, whole.run_id, last_run, max_effort, capped=bool(failed_here)
            )
        )
    return work


def load_raw(
    session: Session, work: PostprocessJob
) -> tuple[RawTranscription, list[RawTranscription], list[DiarizationTurn]]:
    """The whole lesson, every later attempt in order, and the turns."""
    rows = session.execute(
        select(Transcription.id, Transcription.result)
        .where(or_(Transcription.id == work.whole_id, Transcription.whole_id == work.whole_id))
        .order_by(Transcription.id)
    ).all()
    raw = {row_id: RawTranscription.model_validate(result) for row_id, result in rows}
    whole = raw.pop(work.whole_id)
    diarization = session.get_one(Diarization, work.diarization_id)
    return whole, list(raw.values()), DiarizationOutput.model_validate(diarization.result).turns


def record_transcription(session: Session, work: TranscriptionJob, raw: RawTranscription, attempt: Attempt) -> Transcription:
    """What the model said, and the requests it answers. Committed."""
    params = raw.config.model_dump(mode="json")
    run = stage_run(
        work.job.lesson_id,
        Stage.TRANSCRIBE,
        raw.config_name,
        StageRunStatus.OK,
        params,
        attempt,
        raw.decoded_duration_ms,
        None,
    )
    session.add(run)
    session.flush()
    row = Transcription(
        lesson_id=work.job.lesson_id,
        stage_run_id=run.id,
        diarization_id=work.diarization_id,
        whole_id=work.whole_id,
        audio_hash=work.job.content_hash,
        config_name=raw.config_name,
        model_id=raw.config.model_id,
        params=params,
        effort=raw.effort,
        result=raw.model_dump(mode="json"),
    )
    session.add(row)
    session.execute(update(EffortRequest).where(EffortRequest.id.in_(work.request_ids)).values(done_run_id=run.id))
    session.commit()
    return row


def record_postprocessed(
    session: Session,
    work: PostprocessJob,
    done: Postprocessed,
    params: PostprocessParams,
    attempt: Attempt,
    *,
    activate: bool,
) -> Transcript | None:
    """The requests, or, when there are none, the transcript: a new row, unless the
    current one says the same. Committed. Returns the new row."""
    transcript = done.transcript
    run = stage_run(
        work.job.lesson_id,
        Stage.POSTPROCESS,
        transcript.config_name,
        StageRunStatus.OK,
        params.model_dump(mode="json"),
        attempt,
        transcript.decoded_duration_ms,
        None,
    )
    session.add(run)
    session.flush()
    # When a level failed, what was asked of it is kept for --retry-failed.
    if not work.capped:
        session.execute(
            delete(EffortRequest).where(EffortRequest.base_run_id == work.base_run_id, EffortRequest.done_run_id.is_(None))
        )
        session.add_all(
            EffortRequest(
                lesson_id=work.job.lesson_id,
                stage=Stage.TRANSCRIBE,
                base_run_id=work.base_run_id,
                effort=r.effort,
                kind=r.kind.value,
                reason=r.reason,
                start_ms=r.start_ms,
                end_ms=r.end_ms,
            )
            for r in done.requests
        )
    row = None
    result = transcript.model_dump(mode="json")
    if not done.requests and not _is_current(session, work, result, done, activate):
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
            transcription_id=work.whole_id,
            audio_hash=work.job.content_hash,
            config_name=transcript.config_name,
            model_id=transcript.config.model_id,
            params=transcript.config.model_dump(mode="json"),
            result=result,
            check_status=done.status,
            is_active=activate,
        )
        session.add(row)
    session.commit()
    return row


def _is_current(
    session: Session, work: PostprocessJob, result: dict[str, object], done: Postprocessed, activate: bool
) -> bool:
    query = select(Transcript).where(
        Transcript.transcription_id == work.whole_id, Transcript.stage_run_id > work.last_run_id
    )
    if activate:
        query = query.where(Transcript.is_active)
    latest = session.scalars(query.order_by(Transcript.id.desc()).limit(1)).one_or_none()
    return latest is not None and latest.result == result and latest.check_status == done.status


def _current_wholes(session: Session, lesson_ids: list[int], config_name: str) -> dict[int, _Whole]:
    """Each lesson's latest effort 1 transcription with this configuration, if it is of
    the current file and the active diarization."""
    rows = session.execute(
        select(Transcription.lesson_id, Transcription.id, Transcription.stage_run_id, Transcription.diarization_id)
        .join(AudioFile, AudioFile.lesson_id == Transcription.lesson_id)
        .join(Diarization, and_(Diarization.id == Transcription.diarization_id, Diarization.is_active))
        .where(
            Transcription.lesson_id.in_(lesson_ids),
            Transcription.effort == 1,
            Transcription.config_name == config_name,
            Transcription.audio_hash == AudioFile.content_hash,
        )
        .order_by(Transcription.id)
    )
    return {lesson_id: _Whole(row_id, run_id, diarization_id) for lesson_id, row_id, run_id, diarization_id in rows}


def _open_requests(session: Session, wholes: dict[int, _Whole]) -> list[EffortRequest]:
    return list(
        session.scalars(
            select(EffortRequest)
            .where(
                EffortRequest.base_run_id.in_([w.run_id for w in wholes.values()]), EffortRequest.done_run_id.is_(None)
            )
            .order_by(EffortRequest.start_ms, EffortRequest.id)
        )
    )


def _failed_efforts(session: Session, wholes: dict[int, _Whole], efforts: list[str]) -> dict[int, set[int]]:
    """Per lesson, the efforts whose last attempt since its transcription ended in an
    error."""
    level = {name: i for i, name in enumerate(efforts, start=1) if i > 1}
    latest = (
        select(StageRun.lesson_id, StageRun.config_name, func.max(StageRun.id).label("id"))
        .where(
            StageRun.lesson_id.in_(wholes), StageRun.stage == Stage.TRANSCRIBE, StageRun.config_name.in_(list(level))
        )
        .group_by(StageRun.lesson_id, StageRun.config_name)
        .subquery()
    )
    failed: dict[int, set[int]] = defaultdict(set)
    for run in session.scalars(
        select(StageRun).join(latest, latest.c.id == StageRun.id).where(StageRun.status == StageRunStatus.FAILED)
    ):
        if run.config_name is not None and run.id > wholes[run.lesson_id].run_id:
            failed[run.lesson_id].add(level[run.config_name])
    return failed
