"""Cutting a lesson's lines into windows for the model, and putting the replies back
together (plan §2.2)."""

from collections.abc import Sequence
from itertools import pairwise

from pydantic import BaseModel

from data_pipelines.splitting.items import Item, Kind, as_ranges
from data_pipelines.splitting.programs import Program
from data_pipelines.splitting.text import Line

WINDOW_MS = 15 * 60_000
SHARED_MS = 3 * 60_000


class Window(BaseModel):
    # Line numbers, inclusive.
    first: int
    last: int
    # Begins where a caller is announced: nothing continues into it.
    clean_start: bool


def cut(lines: Sequence[Line], program: Program, window_ms: int | None = WINDOW_MS) -> list[Window]:
    """`window_ms` None: the whole lesson at once."""
    if window_ms is None or lines[-1].end_ms - lines[0].start_ms <= window_ms:
        return [Window(first=lines[0].number, last=lines[-1].number, clean_start=True)]
    return _at_callers(lines, program, window_ms) if program.reliable else _by_time(lines, window_ms)


def _at_callers(lines: Sequence[Line], program: Program, window_ms: int) -> list[Window]:
    cuts = [lines[0]]
    callers = program.announcements(lines)
    while lines[-1].end_ms - cuts[-1].start_ms > window_ms:
        later = [c for c in callers if c.number > cuts[-1].number]
        within = [c for c in later if c.start_ms - cuts[-1].start_ms <= window_ms]
        if not later:
            break
        cuts.append(within[-1] if within else later[0])
    # The announcement's line often ends one call and begins the next, so both get it.
    ends = [*(c.number for c in cuts[1:]), lines[-1].number]
    return [Window(first=c.number, last=end, clean_start=True) for c, end in zip(cuts, ends)]


def _by_time(lines: Sequence[Line], window_ms: int) -> list[Window]:
    windows, start = [], lines[0].start_ms
    while True:
        inside = [line.number for line in lines if start <= line.start_ms < start + window_ms]
        is_last = lines[-1].start_ms < start + window_ms
        if inside:
            windows.append(Window(first=inside[0], last=inside[-1], clean_start=not windows))
        if is_last:
            return windows
        start += window_ms - SHARED_MS


def _join(a: Item, b: Item) -> Item:
    def both(field: str) -> list:
        ranges = [*getattr(a, field), *getattr(b, field)]
        return as_ranges(n for r in ranges for n in range(r.first, r.last + 1))

    return a.model_copy(
        update={field: both(field) for field in ("lines", "question", "circumstances", "answer")}
        | {"goes_on_after": b.goes_on_after, "answer_state": b.answer_state}
    )


def _same(a: Item, b: Item) -> Item:
    """One item, from what two neighbouring windows made of it."""
    if a.goes_on_after and b.began_before:
        return _join(a, b)
    if a.goes_on_after:
        return b
    if b.began_before:
        return a
    return a if len(a.numbers) >= len(b.numbers) else b


def _match_on(item: Item) -> set[int]:
    """Questions asked together share answer lines; what tells them apart is where each was
    asked."""
    if item.kind == Kind.QUESTION and item.question:
        return {n for r in item.question for n in range(r.first, r.last + 1)}
    return item.numbers


def merge(windows: Sequence[Window], replies: Sequence[list[Item]]) -> list[Item]:
    """The lesson's items, in order. An empty reply stands for a window that failed."""
    done: list[Item] = []
    # Items of the window before, still to be matched with this one's.
    open_items = list(replies[0])
    for (before, window), items in zip(pairwise(windows), replies[1:]):
        if window.clean_start:
            done += open_items
            open_items = list(items)
            continue
        shared = set(range(window.first, before.last + 1))
        pairs = []
        for i, a in enumerate(open_items):
            for j, b in enumerate(items):
                if a.kind != b.kind:
                    continue
                # The end of an answer whose question is before this window: only the answer
                # can tell whose it is.
                tail = b.began_before and not b.question
                of_a, of_b = (a.numbers, b.numbers) if tail else (_match_on(a), _match_on(b))
                overlap = len(of_a & of_b)
                # An item cut in both windows may have its question in the first only.
                cut_in_both = a.goes_on_after and b.began_before and a.numbers & b.numbers
                least = min(len(of_a & shared), len(of_b & shared))
                if cut_in_both or (overlap and 2 * overlap >= least):
                    pairs.append((overlap, len(a.numbers & b.numbers), -i, -j))
        merged_a: set[int] = set()
        merged_b: dict[int, Item] = {}
        for _, _, i, j in sorted(pairs, reverse=True):
            if -i not in merged_a and -j not in merged_b:
                merged_a.add(-i)
                merged_b[-j] = _same(open_items[-i], items[-j])
        done += [item for i, item in enumerate(open_items) if i not in merged_a]
        open_items = [merged_b.get(j, item) for j, item in enumerate(items)]
    return sorted([*done, *open_items], key=lambda item: (item.first, -len(item.numbers)))
