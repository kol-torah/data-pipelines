"""The audio pipeline (documents/pipelines/audio.md): how the latest run is doing, and what
is stored for one lesson. Read-only. Audio: /api/lab/lessons/{id}/audio."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.schemas.pipeline import (
    HoldRead,
    LessonPipelineView,
    RunView,
    SpeakerShare,
    Stretch,
    TranscriptionRead,
)
from data_pipelines.config import get_settings
from data_pipelines.db.models import Lesson, LessonHold
from data_pipelines.pipelines.audio.progress import RunStatus, read_run_state
from data_pipelines.pipelines.audio.state import audio_lock_held, current_diarization, current_transcription
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcript import RawTranscription
from data_pipelines.processing.transcript_checks import check, missed_speech
from data_pipelines.splitting.lesson_text import lesson_text
from data_pipelines.splitting.text import speaker_names, speech_by_speaker

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("/lessons/{lesson_id}")
def get_lesson_view(lesson_id: int, db: DbSession) -> LessonPipelineView:
    lesson = db.get(Lesson, lesson_id, options=[selectinload(Lesson.series), selectinload(Lesson.audio_file)])
    if lesson is None:
        raise HTTPException(status_code=404)
    settings = get_settings()
    holds = db.scalars(select(LessonHold).where(LessonHold.lesson_id == lesson_id).order_by(LessonHold.created_at))
    audio = lesson.audio_file
    view = LessonPipelineView(
        lesson_id=lesson.id,
        title_he=lesson.title_he,
        series_slug=lesson.series.slug,
        series_name_he=lesson.series.name_he,
        url=lesson.url,
        date=lesson.recorded_at or lesson.published_at,
        audio_cached=audio is not None and (settings.local_cache_dir / audio.storage_key).exists(),
        holds=[
            HoldRead(id=h.id, reason=h.reason, note=h.note, created_at=h.created_at, resolved_at=h.resolved_at)
            for h in holds
        ],
        diarized=False,
        speakers=[],
        transcriptions=[],
        lines=[],
        missed=[],
    )
    diarization = current_diarization(db, lesson_id)
    if diarization is None:
        return view

    turns = DiarizationOutput.model_validate(diarization.result).turns
    names, time = speaker_names(turns), speech_by_speaker(turns)
    view.diarized = True
    view.speakers = [
        SpeakerShare(speaker=name, speech_ms=time[s], share=time[s] / sum(time.values())) for s, name in names.items()
    ]
    said: list[RawTranscription] = []
    for config_name in settings.audio.transcriptions:
        row = current_transcription(db, diarization, config_name)
        if row is None:
            continue
        raw = RawTranscription.model_validate(row.result)
        said.append(raw)
        found = check(raw, settings.audio.checks)
        view.transcriptions.append(
            TranscriptionRead(
                config_name=config_name,
                created_at=row.created_at,
                words_per_minute=found.words_per_minute,
                problems=found.problems(settings.audio.checks),
            )
        )
    if len(said) == len(settings.audio.transcriptions):
        view.lines = lesson_text(db, lesson_id, settings.splitting)[0].lines
        view.missed = [Stretch(start_ms=s, end_ms=e) for s, e in missed_speech(turns, said, settings.audio.checks)]
    return view


@router.get("/run")
def get_run(db: DbSession) -> RunView:
    state = read_run_state()
    held = audio_lock_held(db)
    status = None if state is None else state.status.value
    if state is not None and state.status == RunStatus.RUNNING and not held:
        status = "interrupted"
    return RunView(state=state, lock_held=held, status=status)
