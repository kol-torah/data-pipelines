"""How models divided lessons into questions, and what Itay decided about it
(qa-splitting-test-plan.md §6.1). Audio: /api/lab/lessons/{id}/audio."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.admin_lab_api.schemas.splitting import DividedLesson, Division, LessonDivisions
from data_pipelines.config import get_settings
from data_pipelines.db.models import Lesson
from data_pipelines.splitting.checks import check
from data_pipelines.splitting.items import LineRange
from data_pipelines.splitting.marks import LessonMarks
from data_pipelines.splitting.programs import load_programs
from data_pipelines.splitting.score import score
from data_pipelines.splitting.store import Store

router = APIRouter(prefix="/api/splitting", tags=["splitting"])


def get_store() -> Store:
    return Store.default()


DbSession = Annotated[Session, Depends(get_db)]
Files = Annotated[Store, Depends(get_store)]


@router.get("")
def list_divided(db: DbSession, store: Files) -> list[DividedLesson]:
    lessons = db.scalars(
        select(Lesson).where(Lesson.id.in_(store.lesson_ids())).options(selectinload(Lesson.series)).order_by(Lesson.id)
    )
    return [
        DividedLesson(
            lesson_id=lesson.id,
            title_he=lesson.title_he,
            series_name_he=lesson.series.name_he,
            runs=len(store.runs(lesson.id)),
            has_reference=store.reference(lesson.id) is not None,
            marked=len((marks := store.marks(lesson.id)).items) + len(marks.missing),
        )
        for lesson in lessons
    ]


@router.get("/{lesson_id}")
def get_divisions(lesson_id: int, db: DbSession, store: Files) -> LessonDivisions:
    lesson = db.get(Lesson, lesson_id, options=[selectinload(Lesson.series), selectinload(Lesson.audio_file)])
    runs, reference = store.runs(lesson_id), store.reference(lesson_id)
    if lesson is None or lesson.audio_file is None or (not runs and reference is None):
        raise HTTPException(status_code=404, detail=f"lesson {lesson_id} hasn't been divided")
    text = store.text(runs[-1].text_id if runs else reference.text_id)  # type: ignore[union-attr]
    program = load_programs()[text.series_slug]
    if reference is not None and reference.text_id != text.text_id:
        reference = None

    divisions = []
    if reference is not None:
        divisions.append(
            Division(
                key="reference",
                name="reference",
                model=None,
                created_at=None,
                elapsed_s=None,
                cost_usd=None,
                items=reference.items,
                checks=check(text.lines, reference.items, program),
                failed=[],
                score=None,
                doubts=reference.doubts,
            )
        )
    current = [run for run in runs if run.text_id == text.text_id]
    for run in reversed(current):
        attempts = [a for w in run.windows for a in w.attempts]
        divisions.append(
            Division(
                key=run.run_id,
                name=run.setting_name,
                model=run.setting.model,
                created_at=run.created_at,
                elapsed_s=sum(a.elapsed_s for a in attempts),
                cost_usd=sum(a.cost_usd for a in attempts),
                items=run.items,
                checks=check(text.lines, run.items, program),
                failed=[LineRange(first=w.window.first, last=w.window.last) for w in run.windows if w.items is None],
                score=score(text.lines, reference.items, run.items) if reference is not None else None,
                doubts=[],
            )
        )
    return LessonDivisions(
        lesson_id=lesson.id,
        title_he=lesson.title_he,
        series_name_he=lesson.series.name_he,
        audio_cached=(get_settings().local_cache_dir / lesson.audio_file.storage_key).exists(),
        text_id=text.text_id,
        lines=text.lines,
        divisions=divisions,
        outdated_runs=len(runs) - len(current),
        marks=store.marks(lesson_id),
    )


@router.put("/{lesson_id}/marks")
def save_marks(lesson_id: int, body: LessonMarks, store: Files) -> LessonMarks:
    """All of the lesson's marks at once: one person uses the page."""
    if lesson_id not in store.lesson_ids():
        raise HTTPException(status_code=404, detail=f"lesson {lesson_id} hasn't been divided")
    store.save_marks(lesson_id, body)
    return body
