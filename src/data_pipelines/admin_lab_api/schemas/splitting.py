"""Looking over how models divided a lesson into questions."""

from datetime import datetime

from pydantic import BaseModel

from data_pipelines.splitting.checks import Checks
from data_pipelines.splitting.items import Item, LineRange
from data_pipelines.splitting.marks import LessonMarks
from data_pipelines.splitting.score import Score
from data_pipelines.splitting.store import Doubt
from data_pipelines.splitting.text import Line


class DividedLesson(BaseModel):
    lesson_id: int
    title_he: str | None
    series_name_he: str
    runs: int
    has_reference: bool
    marked: int


class Division(BaseModel):
    """What one run made of the lesson, or Claude's reference."""

    key: str
    # The setting's name; "reference" for the reference.
    name: str
    model: str | None
    created_at: datetime | None
    elapsed_s: float | None
    cost_usd: float | None
    items: list[Item]
    checks: Checks
    # Windows with no usable reply: nothing in them was divided.
    failed: list[LineRange]
    # Against the reference, when there is one.
    score: Score | None
    # The reference's own.
    doubts: list[Doubt]


class LessonDivisions(BaseModel):
    lesson_id: int
    title_he: str | None
    series_name_he: str
    audio_cached: bool
    text_id: str
    lines: list[Line]
    # The reference first, then the newest run first.
    divisions: list[Division]
    # Made from an older text, so their line numbers mean something else.
    outdated_runs: int
    marks: LessonMarks
