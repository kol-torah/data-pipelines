"""What Itay decided about items (plan §6.1). A mark belongs to the lines, not to the
model that found them, so the same item from another model is already marked."""

from enum import StrEnum

from pydantic import BaseModel

from data_pipelines.splitting.items import Kind, LineRange


class Verdict(StrEnum):
    RIGHT = "right"
    NOT_A_QUESTION = "not_a_question"
    # Several questions in one item.
    JOINED = "joined"
    # Part of another item's question.
    PART = "part"
    WRONG_START = "wrong_start"
    ANSWER_CUT = "answer_cut"
    WRONG_KIND = "wrong_kind"


class ItemMark(BaseModel):
    text_id: str
    kind: Kind
    lines: list[LineRange]
    question: list[LineRange]
    circumstances: list[LineRange]
    answer: list[LineRange]
    verdict: Verdict
    note: str = ""


class MissingQuestion(BaseModel):
    """A question asked at this line that no model found."""

    text_id: str
    line: int
    note: str = ""


class LessonMarks(BaseModel):
    items: list[ItemMark] = []
    missing: list[MissingQuestion] = []
