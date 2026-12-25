"""What code can notice about a division without knowing the right one (plan §3, §2.1)."""

from collections.abc import Sequence

from pydantic import BaseModel

from data_pipelines.splitting.items import Item, Kind, LineRange, as_ranges
from data_pipelines.splitting.programs import Program
from data_pipelines.splitting.text import Line

# Shorter stretches in no item are greetings and half sentences.
UNCOVERED_MS = 15_000


class Checks(BaseModel):
    # Stretches in no item.
    uncovered: list[LineRange]
    # A caller was announced here and no question came before the next one.
    callers_without_question: list[int]


def check(lines: Sequence[Line], items: Sequence[Item], program: Program) -> Checks:
    by_number = {line.number: line for line in lines}
    covered = {n for item in items for n in item.numbers}
    uncovered = [
        r
        for r in as_ranges(n for n in by_number if n not in covered)
        if by_number[r.last].end_ms - by_number[r.first].start_ms >= UNCOVERED_MS
    ]
    callers = [c.number for c in program.announcements(lines)]
    asked = {item.first for item in items if item.kind == Kind.QUESTION}
    return Checks(
        uncovered=uncovered,
        callers_without_question=[
            caller
            for caller, following in zip(callers, [*callers[1:], lines[-1].number + 1])
            if not any(caller <= n < following for n in asked)
        ],
    )
