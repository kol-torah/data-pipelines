"""Comparing models on whole lessons, and recording what was really said where they
differ. Reads the models' own words (`transcriptions`, effort 1), before any retry or
post-processing, so a column is one model. Audio: /api/lab/lessons/{id}/audio."""

from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, selectinload

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.schemas.comparison import (
    ComparedLesson,
    ComparedRun,
    ComparedSegment,
    ConfigScore,
    LessonComparison,
    ReferenceRead,
    ReferenceWrite,
)
from data_pipelines.config import get_settings
from data_pipelines.db.models import AudioFile, Diarization, Lesson, Transcription, TranscriptReference
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.meaning import MeaningWords
from data_pipelines.processing.reference_score import Passage, score_passage, whole_segments
from data_pipelines.processing.text import comparable_words
from data_pipelines.processing.transcript import RawTranscription
from data_pipelines.processing.turns import dominant_speaker, running_ends

router = APIRouter(prefix="/api/pipeline/comparisons", tags=["comparison"])

DbSession = Annotated[Session, Depends(get_db)]


def _configured() -> set[str]:
    """A configuration taken out of config.toml is no longer compared; what it said stays
    stored."""
    return set(get_settings().audio.transcription_configs)


def _latest_wholes(db: Session, lesson_ids: list[int] | None = None) -> dict[int, dict[str, int]]:
    """Lesson → configuration → its latest whole transcription, of the current file and
    the active diarization."""
    query = (
        select(Transcription.lesson_id, Transcription.config_name, Transcription.id)
        .join(AudioFile, AudioFile.lesson_id == Transcription.lesson_id)
        .join(Diarization, and_(Diarization.id == Transcription.diarization_id, Diarization.is_active))
        .where(
            Transcription.effort == 1,
            Transcription.audio_hash == AudioFile.content_hash,
            Transcription.config_name.in_(_configured()),
        )
        .order_by(Transcription.id)
    )
    if lesson_ids is not None:
        query = query.where(Transcription.lesson_id.in_(lesson_ids))
    latest: dict[int, dict[str, int]] = defaultdict(dict)
    for lesson_id, config_name, row_id in db.execute(query):
        latest[lesson_id][config_name] = row_id
    return latest


def _references(db: Session, lesson_ids: list[int] | None = None) -> list[TranscriptReference]:
    """Those of the current files."""
    query = (
        select(TranscriptReference)
        .join(AudioFile, AudioFile.lesson_id == TranscriptReference.lesson_id)
        .where(TranscriptReference.audio_hash == AudioFile.content_hash)
        .order_by(TranscriptReference.start_ms, TranscriptReference.id)
    )
    if lesson_ids is not None:
        query = query.where(TranscriptReference.lesson_id.in_(lesson_ids))
    return list(db.scalars(query))


def _read(row: TranscriptReference) -> ReferenceRead:
    return ReferenceRead(
        id=row.id, start_ms=row.start_ms, end_ms=row.end_ms, before=row.before, after=row.after, text=row.text
    )


@router.get("")
def list_compared(db: DbSession) -> list[ComparedLesson]:
    """Lessons at least two configurations transcribed."""
    wholes = {lesson_id: configs for lesson_id, configs in _latest_wholes(db).items() if len(configs) > 1}
    counts = {
        lesson_id: count
        for lesson_id, count in db.execute(
            select(TranscriptReference.lesson_id, func.count()).group_by(TranscriptReference.lesson_id)
        )
    }
    lessons = db.scalars(
        select(Lesson).where(Lesson.id.in_(wholes)).options(selectinload(Lesson.series)).order_by(Lesson.id)
    )
    return [
        ComparedLesson(
            lesson_id=lesson.id,
            title_he=lesson.title_he,
            series_name_he=lesson.series.name_he,
            configs=sorted(wholes[lesson.id]),
            references=counts.get(lesson.id, 0),
        )
        for lesson in lessons
    ]


@router.get("/scores")
def get_scores(db: DbSession) -> list[ConfigScore]:
    """Every configuration against every corrected passage it transcribed."""
    meaning = MeaningWords.load()
    passages: dict[int, list[Passage]] = defaultdict(list)
    for r in _references(db):
        if r.text is not None:
            passages[r.lesson_id].append(Passage(r.start_ms, r.end_ms, r.before, r.text, r.after))
    totals: dict[str, ConfigScore] = {}
    for lesson_id, configs in _latest_wholes(db, list(passages)).items():
        for config_name, row_id in configs.items():
            total = totals.setdefault(
                config_name, ConfigScore(config_name=config_name, passages=0, exact=0, meaning_changed=0, words=0, errors=0)
            )
            segments = whole_segments(RawTranscription.model_validate(db.get_one(Transcription, row_id).result))
            for passage in passages[lesson_id]:
                score = score_passage(passage, segments)
                total.passages += 1
                total.exact += score.errors == 0
                total.meaning_changed += meaning.ideas(score.heard) != meaning.ideas(comparable_words(passage.text))
                total.words += score.words
                total.errors += score.errors
    return sorted(totals.values(), key=lambda t: t.config_name)


@router.get("/{lesson_id}")
def get_comparison(lesson_id: int, db: DbSession) -> LessonComparison:
    lesson = db.get(Lesson, lesson_id, options=[selectinload(Lesson.series), selectinload(Lesson.audio_file)])
    configs = _latest_wholes(db, [lesson_id]).get(lesson_id)
    if lesson is None or lesson.audio_file is None or not configs:
        raise HTTPException(status_code=404, detail=f"lesson {lesson_id} has no transcriptions to compare")
    rows = [db.get_one(Transcription, row_id) for _, row_id in sorted(configs.items())]
    diarization = db.get_one(Diarization, rows[0].diarization_id)
    turns = sorted(DiarizationOutput.model_validate(diarization.result).turns, key=lambda t: t.start_ms)
    ends = running_ends(turns)
    speech: dict[str, int] = defaultdict(int)
    for turn in turns:
        speech[turn.speaker] += turn.end_ms - turn.start_ms

    def run(row: Transcription) -> ComparedRun:
        raw = RawTranscription.model_validate(row.result)
        return ComparedRun(
            transcription_id=row.id,
            config_name=row.config_name,
            model_id=row.model_id,
            beam_size=raw.config.beam_size,
            elapsed_s=raw.elapsed_s,
            segments=[
                ComparedSegment(
                    start_ms=s.start_ms,
                    end_ms=s.end_ms,
                    text=s.text,
                    speaker=dominant_speaker(s.start_ms, s.end_ms, turns, ends),
                )
                for s in whole_segments(raw)
            ],
        )

    runs = [run(row) for row in rows]
    meaning = MeaningWords.load()
    spoken = {word for r in runs for s in r.segments for word in comparable_words(s.text)}
    return LessonComparison(
        lesson_id=lesson.id,
        title_he=lesson.title_he,
        series_name_he=lesson.series.name_he,
        audio_cached=(get_settings().local_cache_dir / lesson.audio_file.storage_key).exists(),
        speakers=sorted(speech, key=lambda s: -speech[s]),
        runs=runs,
        meaning_words={word: idea for word in sorted(spoken) if (idea := meaning.idea(word)) is not None},
        references=[_read(r) for r in _references(db, [lesson_id])],
    )


@router.post("/{lesson_id}/references")
def add_reference(lesson_id: int, body: ReferenceWrite, db: DbSession) -> ReferenceRead:
    audio = db.scalar(select(AudioFile).where(AudioFile.lesson_id == lesson_id))
    if audio is None or audio.content_hash is None:
        raise HTTPException(status_code=404, detail=f"lesson {lesson_id} has no audio")
    row = TranscriptReference(lesson_id=lesson_id, audio_hash=audio.content_hash, **body.model_dump())
    db.add(row)
    db.commit()
    return _read(row)


@router.put("/references/{reference_id}")
def change_reference(reference_id: int, body: ReferenceWrite, db: DbSession) -> ReferenceRead:
    row = db.get(TranscriptReference, reference_id)
    if row is None:
        raise HTTPException(status_code=404)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    db.commit()
    return _read(row)


@router.delete("/references/{reference_id}", status_code=204)
def delete_reference(reference_id: int, db: DbSession) -> None:
    row = db.get(TranscriptReference, reference_id)
    if row is None:
        raise HTTPException(status_code=404)
    db.delete(row)
    db.commit()
