"""A division against the reference (plan §6)."""

from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from data_pipelines.splitting.items import Item, Kind, Origin
from data_pipelines.splitting.text import Line

START_OFF_MS = 5_000
# An answer that ends this much before the reference's may have lost a reservation.
ANSWER_CUT_MS = 5_000
# Two questions are the same matter when this share of the shorter one's lines is shared.
SAME_SHARE = 0.5


class Score(BaseModel):
    # Without those the rabbi raised himself, whose number is a matter of judgement.
    questions: int
    found: int
    missed: int
    # Overlaps no question of the reference.
    invented: int
    # One item that holds several of the reference's questions.
    joined: int
    # One question of the reference given as several items.
    split: int
    start_off: int
    answer_cut: int

    @staticmethod
    def total(scores: Sequence["Score"]) -> "Score":
        return Score(**{name: sum(getattr(s, name) for s in scores) for name in Score.model_fields})


def asked(items: Sequence[Item]) -> list[Item]:
    """Questions put by callers or read out."""
    return [i for i in items if i.kind == Kind.QUESTION and i.origin != Origin.RABBI]


def same_matter(a: Item, b: Item) -> bool:
    return len(a.numbers & b.numbers) / min(len(a.numbers), len(b.numbers)) >= SAME_SHARE


def answer_end(by_number: Mapping[int, Line], item: Item) -> int:
    return max((by_number[r.last].end_ms for r in item.answer), default=0)


def score(lines: Sequence[Line], reference: Sequence[Item], items: Sequence[Item]) -> Score:
    by_number = {line.number: line for line in lines}
    wanted, given = asked(reference), asked(items)
    matches = [(w, [g for g in given if same_matter(w, g)]) for w in wanted]

    # One to one, the closest first; what is left over is joined or split.
    pairs: list[tuple[Item, Item]] = []
    used_wanted, used_given = set(), set()
    ranked = sorted(
        ((len(w.numbers & g.numbers) / len(w.numbers | g.numbers), i, given.index(g)) for i, (w, gs) in enumerate(matches) for g in gs),
        reverse=True,
    )
    for _, i, j in ranked:
        if i not in used_wanted and j not in used_given:
            used_wanted.add(i)
            used_given.add(j)
            pairs.append((wanted[i], given[j]))

    real = [i for i in reference if i.kind == Kind.QUESTION]
    left = [g for j, g in enumerate(given) if j not in used_given]

    return Score(
        questions=len(wanted),
        found=len(pairs),
        missed=sum(1 for _, gs in matches if not gs),
        joined=sum(1 for i, (_, gs) in enumerate(matches) if gs and i not in used_wanted),
        invented=sum(1 for g in left if not any(same_matter(w, g) for w in real)),
        split=sum(1 for g in left if any(same_matter(w, g) for w in wanted)),
        start_off=sum(1 for w, g in pairs if abs(by_number[w.first].start_ms - by_number[g.first].start_ms) > START_OFF_MS),
        answer_cut=sum(1 for w, g in pairs if answer_end(by_number, w) - answer_end(by_number, g) > ANSWER_CUT_MS),
    )
