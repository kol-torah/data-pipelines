"""What a model returns for a window, and what a lesson's division is made of (plan §3)."""

from collections.abc import Iterable
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Kind(StrEnum):
    QUESTION = "question"
    TEACHING = "teaching"
    ANNOUNCEMENT = "announcement"
    IRRELEVANT = "irrelevant"
    OTHER = "other"


class Origin(StrEnum):
    CALLER = "caller"
    READ_OUT = "read_out"
    # Raised by the rabbi while answering someone else's question.
    RABBI = "rabbi"


class AnswerState(StrEnum):
    ANSWERED = "answered"
    UNANSWERED = "unanswered"
    REFERRED = "referred"


class LineRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first: int
    last: int


class Item(BaseModel):
    # No defaults: hosted models' strict mode wants every field required.
    model_config = ConfigDict(extra="forbid")

    kind: Kind
    title: str = Field(description="A few words in Hebrew")
    began_before: bool = Field(description="The item seems to begin before this text")
    goes_on_after: bool = Field(description="The item seems to go on after this text")
    lines: list[LineRange] = Field(description="All its lines. Empty for a question")
    question: list[LineRange] = Field(description="Lines where the question is asked. Empty for other kinds")
    circumstances: list[LineRange] = Field(description="Circumstances given later than the question itself")
    answer: list[LineRange] = Field(description="Lines of the rabbi's answer")
    origin: Origin | None = Field(description="Null for other kinds")
    answer_state: AnswerState | None = Field(description="Null for other kinds")

    @property
    def ranges(self) -> list[LineRange]:
        return [*self.lines, *self.question, *self.circumstances, *self.answer]

    @property
    def numbers(self) -> set[int]:
        return covered(self.ranges)

    @property
    def first(self) -> int:
        return min(r.first for r in self.ranges)


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[Item]


def tidy(item: Item) -> Item:
    """Some models also give a question's whole stretch as its `lines`, with whatever is
    between its parts."""
    if item.kind == Kind.QUESTION and (item.question or item.answer):
        return item.model_copy(update={"lines": []})
    return item


def covered(ranges: Iterable[LineRange]) -> set[int]:
    return {n for r in ranges for n in range(r.first, r.last + 1)}


def as_ranges(numbers: Iterable[int]) -> list[LineRange]:
    ranges: list[LineRange] = []
    for n in sorted(set(numbers)):
        if ranges and n == ranges[-1].last + 1:
            ranges[-1].last = n
        else:
            ranges.append(LineRange(first=n, last=n))
    return ranges


def problems(reply: Reply, first: int, last: int) -> list[str]:
    """Why a reply for lines first–last can't be used; empty if it can."""
    found = [] if reply.items else ["no items"]
    for i, item in enumerate(reply.items, start=1):
        if not item.ranges:
            found.append(f"item {i} has no lines")
        if item.kind == Kind.QUESTION and not item.question and not item.answer:
            found.append(f"item {i} is a question with neither question nor answer lines")
        for r in item.ranges:
            if r.last < r.first:
                found.append(f"item {i}: lines {r.first}-{r.last} are the wrong way round")
            elif r.first < first or r.last > last:
                found.append(f"item {i}: lines {r.first}-{r.last} aren't in this text ({first}-{last})")
    return found
