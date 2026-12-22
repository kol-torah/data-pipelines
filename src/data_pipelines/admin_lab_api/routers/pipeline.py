"""Review of what the audio pipeline stored (m1-transcripts-plan.md §8): a manifest's
lessons at a glance, and one lesson's diarization and transcript against its audio.
Read-only. The audio itself is served by /api/lab/lessons/{id}/audio."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.schemas.pipeline import (
    DiarizationRead,
    HoldRead,
    LessonPipelineView,
    ManifestRow,
    RunView,
    SegmentRead,
    SpeakerShare,
    TranscriptRead,
    TranscriptSummary,
)
from data_pipelines.config import REPO_ROOT, get_settings
from data_pipelines.db.models import Diarization, Lesson, LessonHold, Transcript
from data_pipelines.pipelines.audio.manifest import load_manifest
from data_pipelines.pipelines.audio.progress import RunStatus, read_run_state
from data_pipelines.pipelines.audio.state import audio_lock_held
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcript import Problem, WindowedTranscript
from data_pipelines.processing.transcript_checks import speech_ms, words_per_minute
from data_pipelines.processing.turns import dominant_speaker, running_ends

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])

DbSession = Annotated[Session, Depends(get_db)]

# Manifests the app can show, by name. Paths, not a free parameter: the API reads
# nothing outside the repo.
MANIFESTS: dict[str, Path] = {"pilot": REPO_ROOT / "evaluation" / "qa" / "pilot.toml"}


def _lesson(db: Session, lesson_id: int) -> Lesson:
    lesson = db.get(
        Lesson,
        lesson_id,
        options=[selectinload(Lesson.series), selectinload(Lesson.audio_file)],
    )
    if lesson is None:
        raise HTTPException(status_code=404)
    return lesson


def _diarization_read(row: Diarization) -> DiarizationRead:
    output = DiarizationOutput.model_validate(row.result)
    time: dict[str, int] = {}
    count: dict[str, int] = {}
    for turn in output.turns:
        time[turn.speaker] = time.get(turn.speaker, 0) + turn.end_ms - turn.start_ms
        count[turn.speaker] = count.get(turn.speaker, 0) + 1
    total = sum(time.values()) or 1
    return DiarizationRead(
        id=row.id,
        model_id=row.model_id,
        is_active=row.is_active,
        created_at=row.created_at,
        decoded_duration_ms=output.decoded_duration_ms,
        elapsed_s=output.elapsed_s,
        turns=output.turns,
        speakers=[
            SpeakerShare(speaker=s, speech_ms=ms, share=ms / total, turns=count[s])
            for s, ms in sorted(time.items(), key=lambda item: -item[1])
        ],
    )


def _summary(row: Transcript) -> TranscriptSummary:
    return TranscriptSummary(
        id=row.id,
        config_name=row.config_name,
        check_status=row.check_status,
        is_active=row.is_active,
        created_at=row.created_at,
        diarization_id=row.diarization_id,
    )


def _transcript_read(row: Transcript, diarization: Diarization, active_diarization_id: int | None) -> TranscriptRead:
    result = WindowedTranscript.model_validate(row.result)
    turns = sorted(DiarizationOutput.model_validate(diarization.result).turns, key=lambda t: t.start_ms)
    ends = running_ends(turns)
    unresolved: dict[int, list[Problem]] = {}
    retried: set[int] = set()
    for check in result.window_checks:
        if check.resolved:
            # A filled gap replaces nothing: its own segments say so (`filled`).
            if check.problem != "gap":
                retried.add(check.window)
        else:
            unresolved.setdefault(check.window, []).append(check.problem)
    return TranscriptRead(
        **_summary(row).model_dump(),
        stale=row.diarization_id != active_diarization_id,
        windows=result.windows,
        segments=[
            SegmentRead(
                **segment.model_dump(),
                speaker=dominant_speaker(segment.start_ms, segment.end_ms, turns, ends),
                problems=[] if segment.no_speech else unresolved.get(segment.window, []),
                from_retry=segment.filled or segment.window in retried,
            )
            for segment in result.segments
        ],
        window_checks=result.window_checks,
        clip_checks=result.clip_checks,
        decoded_duration_ms=result.decoded_duration_ms,
        elapsed_s=result.elapsed_s,
        words_per_minute=words_per_minute(result.segments, result.decoded_duration_ms),
    )


@router.get("/lessons/{lesson_id}")
def get_lesson_view(lesson_id: int, db: DbSession, transcript: int | None = None) -> LessonPipelineView:
    lesson = _lesson(db, lesson_id)
    holds = db.scalars(select(LessonHold).where(LessonHold.lesson_id == lesson_id).order_by(LessonHold.created_at)).all()
    active_diarization = db.scalar(
        select(Diarization).where(Diarization.lesson_id == lesson_id, Diarization.is_active)
    )
    transcripts = db.scalars(
        select(Transcript).where(Transcript.lesson_id == lesson_id).order_by(Transcript.created_at.desc(), Transcript.id.desc())
    ).all()
    if transcript is not None:
        chosen = next((t for t in transcripts if t.id == transcript), None)
        if chosen is None:
            raise HTTPException(status_code=404, detail=f"lesson {lesson_id} has no transcript {transcript}")
    else:
        chosen = next((t for t in transcripts if t.is_active), None)

    # A transcript is shown against the diarization it was made from, which is the
    # active one unless the lesson was diarized again since.
    shown_diarization = active_diarization
    if chosen is not None and (active_diarization is None or chosen.diarization_id != active_diarization.id):
        shown_diarization = db.get(Diarization, chosen.diarization_id)

    audio = lesson.audio_file
    return LessonPipelineView(
        lesson_id=lesson.id,
        title_he=lesson.title_he,
        series_slug=lesson.series.slug,
        series_name_he=lesson.series.name_he,
        url=lesson.url,
        date=lesson.recorded_at or lesson.published_at,
        audio_cached=audio is not None and (get_settings().local_cache_dir / audio.storage_key).exists(),
        holds=[
            HoldRead(id=h.id, reason=h.reason, note=h.note, created_at=h.created_at, resolved_at=h.resolved_at)
            for h in holds
        ],
        diarization=_diarization_read(shown_diarization) if shown_diarization is not None else None,
        transcripts=[_summary(t) for t in transcripts],
        transcript=(
            _transcript_read(chosen, shown_diarization, active_diarization.id if active_diarization else None)
            if chosen is not None and shown_diarization is not None
            else None
        ),
    )


@router.get("/run")
def get_run(db: DbSession) -> RunView:
    state = read_run_state()
    held = audio_lock_held(db)
    status = None if state is None else state.status.value
    if state is not None and state.status == RunStatus.RUNNING and not held:
        status = "interrupted"
    return RunView(state=state, lock_held=held, status=status)


@router.get("/manifests/{name}")
def get_manifest(name: str, db: DbSession) -> list[ManifestRow]:
    path = MANIFESTS.get(name)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail=f"no manifest {name!r}")
    entries = load_manifest(path).episode
    ids = [e.lesson for e in entries]
    lessons = {
        lesson.id: lesson
        for lesson in db.scalars(
            select(Lesson).where(Lesson.id.in_(ids)).options(selectinload(Lesson.series), selectinload(Lesson.audio_file))
        )
    }
    diarizations = {
        d.lesson_id: d for d in db.scalars(select(Diarization).where(Diarization.lesson_id.in_(ids), Diarization.is_active))
    }
    transcripts = {
        t.lesson_id: t for t in db.scalars(select(Transcript).where(Transcript.lesson_id.in_(ids), Transcript.is_active))
    }
    open_holds: dict[int, list[LessonHold]] = {}
    for hold in db.scalars(select(LessonHold).where(LessonHold.lesson_id.in_(ids), LessonHold.resolved_at.is_(None))):
        open_holds.setdefault(hold.lesson_id, []).append(hold)

    rows = []
    for entry in entries:
        lesson = lessons.get(entry.lesson)
        if lesson is None:
            continue
        diarization = diarizations.get(lesson.id)
        output = DiarizationOutput.model_validate(diarization.result) if diarization else None
        row = transcripts.get(lesson.id)
        result = WindowedTranscript.model_validate(row.result) if row else None
        unresolved_windows: set[int] = set()
        if result is not None:
            unresolved_windows = {c.window for c in result.window_checks if not c.resolved}
        offsets = [abs(c.expected_offset_ms) for c in result.clip_checks if c.expected_offset_ms is not None] if result else []
        rows.append(
            ManifestRow(
                lesson_id=lesson.id,
                reason=entry.reason,
                title_he=lesson.title_he,
                series_slug=lesson.series.slug,
                series_name_he=lesson.series.name_he,
                duration_ms=(
                    output.decoded_duration_ms
                    if output
                    else round(lesson.audio_file.duration_s * 1000)
                    if lesson.audio_file and lesson.audio_file.duration_s
                    else None
                ),
                speakers=len({t.speaker for t in output.turns}) if output else None,
                transcript_status=row.check_status if row else None,
                config_name=row.config_name if row else None,
                segments=len(result.segments) if result else None,
                unresolved_windows=len(unresolved_windows) if result else None,
                unresolved_speech_ms=(
                    sum(speech_ms(w, output.turns) for w in result.windows if w.index in unresolved_windows)
                    if result and output
                    else None
                ),
                worst_clip_offset_ms=max(offsets) if offsets else None,
                unmatched_clips=sum(not c.matched for c in result.clip_checks) if result else None,
                open_holds=[h.reason for h in open_holds.get(lesson.id, [])],
            )
        )
    return rows
