"""Finding a corrected passage in a transcription and counting its errors."""

import pytest

from data_pipelines.processing.reference_score import Passage, PassageScore, score_passage
from data_pipelines.processing.compare import TimedText


def said(text: str, at: int = 60_000) -> list[TimedText]:
    return [
        TimedText(0, 5_000, "אסור לאכול חמץ בפסח"),  # the same words, far away
        TimedText(at, at + 6_000, "אז השאלה היא כזאת"),
        TimedText(at + 6_000, at + 12_000, text),
        TimedText(at + 200_000, at + 205_000, "אסור לאכול חמץ בפסח"),
    ]


def passage(text: str) -> Passage:
    return Passage(66_000, 70_000, before="הרב פוסק כאן", text=text, after="לפי כל הדעות")


@pytest.mark.parametrize(
    ("correct", "heard", "score"),
    [
        ("אסור לאכול", "הרב פוסק כאן אסור לאכול לפי כל הדעות", (2, 0)),
        ("אסור לאכול", "הרב פוסק כאן מותר לאכול לפי כל הדעות", (2, 1)),
        ("אסור לאכול", "הרב פוסק כאן לאכול לפי כל הדעות", (2, 1)),
        ("אסור לאכול", "הרב פוסק כאן לפי כל הדעות", (2, 2)),
        ("אסור לאכול", "הרב פוסק כאן אסור ממש לאכול לפי כל הדעות", (2, 1)),
        # Nothing was said there, and a model made something up.
        ("", "הרב פוסק כאן לפי כל הדעות", (0, 0)),
        ("", "הרב פוסק כאן תודה רבה לפי כל הדעות", (0, 2)),
        # A mistake beside the passage isn't the passage's.
        ("אסור לאכול", "הרב פותח כאן אסור לאכול לפי רוב הדעות", (2, 0)),
        # Punctuation, points and gershayim aren't words.
        ("הרמב״ם אָסַר", "הרב פוסק, כאן: הרמבם אסר, לפי כל הדעות.", (2, 0)),
    ],
)
def test_errors_inside_the_passage(correct: str, heard: str, score: tuple[int, int]) -> None:
    result = score_passage(passage(correct), said(heard))
    assert (result.words, result.errors) == score


def test_a_passage_split_over_segments_or_a_little_off_in_time() -> None:
    split = [TimedText(63_000, 65_000, "הרב פוסק כאן אסור"), TimedText(65_000, 68_000, "לאכול לפי כל הדעות")]
    assert score_passage(passage("אסור לאכול"), split) == PassageScore(2, 0, ["אסור", "לאכול"])


def test_a_model_that_said_nothing_there_missed_every_word() -> None:
    assert score_passage(passage("אסור לאכול"), []) == PassageScore(2, 2, [])


def test_what_was_heard_in_the_passages_place() -> None:
    extra = score_passage(passage("אסור לאכול"), said("הרב פוסק כאן לא אסור לאכול לפי כל הדעות"))
    assert extra.heard == ["לא", "אסור", "לאכול"]
    assert score_passage(passage("לא אסור"), said("הרב פוסק כאן אסור לפי כל הדעות")).heard == ["אסור"]
