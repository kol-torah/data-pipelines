"""Two models' divisions of one lesson: where they disagree, and what both get wrong (plan §6)."""

from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel

from data_pipelines.splitting.items import Item, Kind, LineRange, Origin, as_ranges, covered
from data_pipelines.splitting.score import ANSWER_CUT_MS, START_OFF_MS, answer_end, asked, same_matter
from data_pipelines.splitting.text import Line


class Difference(StrEnum):
    ONLY_ONE = "only one has a question"
    DIVIDED = "divided into a different number of questions"
    START = "starts elsewhere"
    ANSWER = "answer ends elsewhere"


class Place(BaseModel):
    """A stretch both models divided, or only one did."""

    first: list[Item]
    second: list[Item]
    # Empty when the two agree.
    differences: list[Difference]

    @property
    def lines(self) -> list[LineRange]:
        return as_ranges(covered(r for i in [*self.first, *self.second] for r in i.ranges))


class SharedMistake(BaseModel):
    """Wrong in both, so no judge would be asked."""

    what: str
    lines: list[LineRange]


def places(lines: Sequence[Line], first: Sequence[Item], second: Sequence[Item]) -> list[Place]:
    """In the order of the lesson. Matters only the rabbi raised are left out, as in the scores."""
    by_number = {line.number: line for line in lines}
    ours = [i for i in first if i.kind == Kind.QUESTION]
    theirs = [i for i in second if i.kind == Kind.QUESTION]

    # Each group holds the questions of both that share lines, directly or through one another.
    groups: list[tuple[list[Item], list[Item]]] = [([i], []) for i in ours]
    for item in theirs:
        touching = [g for g in groups if any(same_matter(item, other) for other in g[0])]
        groups = [g for g in groups if g not in touching]
        groups.append(([i for g in touching for i in g[0]], [*(i for g in touching for i in g[1]), item]))

    def differences(a: list[Item], b: list[Item]) -> list[Difference]:
        if not a or not b:
            return [Difference.ONLY_ONE]
        if len(a) > 1 or len(b) > 1:
            return [Difference.DIVIDED]
        found = []
        if abs(by_number[a[0].first].start_ms - by_number[b[0].first].start_ms) > START_OFF_MS:
            found.append(Difference.START)
        if abs(answer_end(by_number, a[0]) - answer_end(by_number, b[0])) > ANSWER_CUT_MS:
            found.append(Difference.ANSWER)
        return found

    kept = [(a, b) for a, b in groups if any(i.origin != Origin.RABBI for i in [*a, *b])]
    return sorted((Place(first=a, second=b, differences=differences(a, b)) for a, b in kept), key=lambda p: p.lines[0].first)


def shared_mistakes(lines: Sequence[Line], reference: Sequence[Item], found: Sequence[Place]) -> list[SharedMistake]:
    by_number = {line.number: line for line in lines}
    wanted = asked(reference)
    real = [i for i in reference if i.kind == Kind.QUESTION]
    given = [i for p in found for i in [*p.first, *p.second]]
    mistakes = [SharedMistake(what="missed", lines=as_ranges(w.numbers)) for w in wanted if not any(same_matter(w, g) for g in given)]
    for place in found:
        if place.differences:
            continue
        a, b = place.first[0], place.second[0]
        matching = [w for w in wanted if same_matter(w, a) and same_matter(w, b)]
        if not any(same_matter(r, a) or same_matter(r, b) for r in real):
            mistakes.append(SharedMistake(what="invented", lines=place.lines))
        elif len(matching) > 1:
            mistakes.append(SharedMistake(what="joined", lines=place.lines))
        elif len(matching) == 1:
            w = matching[0]
            if all(abs(by_number[w.first].start_ms - by_number[i.first].start_ms) > START_OFF_MS for i in (a, b)):
                mistakes.append(SharedMistake(what="start off", lines=place.lines))
            if all(answer_end(by_number, w) - answer_end(by_number, i) > ANSWER_CUT_MS for i in (a, b)):
                mistakes.append(SharedMistake(what="answer cut", lines=place.lines))
    return mistakes
