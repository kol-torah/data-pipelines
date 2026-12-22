"""Words that can change an answer (processing/meaning.py, evaluation/qa/meaning_words.txt)."""

import pytest

from data_pipelines.processing.meaning import MeaningWords
from data_pipelines.processing.text import comparable_words

MEANING = MeaningWords.load()


def ideas(text: str) -> list[str]:
    return MEANING.ideas(comparable_words(text))


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("הוא יוצא ידי חובה", "הוא לא יוצא ידי חובה"),
        ("מותר לעשות", "אסור לעשות"),
        ("לספרדים מותר", "לאשכנזים מותר"),
        ("רק בפסח", "בפסח"),
        ("זה חייב", "זה פטור"),
        ("אמר שמותר", "אמר שאסור"),
    ],
)
def test_a_changed_answer(one: str, other: str) -> None:
    assert ideas(one) != ideas(other)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("אז הוא לא יוצא", "והוא לא יצא"),
        ("האוכל הזה אסור", "האוכל הזה, אסורה"),
        ("ושלא יעשה", "לא יעשה"),
        ("כשבשבת", "שבת"),
        # Words that only end like one of them.
        ("הכוס מלאה מלא עולם", "הכוס עולם"),
        ("ראה ברק", "ראה"),
        ("לכן הוא", "הוא"),
    ],
)
def test_only_the_wording_changed(one: str, other: str) -> None:
    assert ideas(one) == ideas(other)
