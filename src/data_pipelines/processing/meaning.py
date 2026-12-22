"""Words that can turn an answer around (evaluation/qa/meaning_words.txt): whether two
versions of a passage differ in one, rather than only in wording."""

import re
from collections.abc import Iterable
from pathlib import Path

from data_pipelines.config import REPO_ROOT
from data_pipelines.processing.text import comparable_words

MEANING_WORDS = REPO_ROOT / "evaluation" / "qa" / "meaning_words.txt"

_PREFIX = re.compile("ו?(?:כש|ש|ד)?[הבלכמ]{0,2}")
# Words of two letters are too easily the end of another one: מלא, ברק.
_SHORT_PREFIX = re.compile("ו?(?:כש|ש|ד)?")


class MeaningWords:
    def __init__(self, ideas: dict[str, str]) -> None:
        # Form → the idea it stands for.
        self._ideas = ideas

    @classmethod
    def load(cls, path: Path = MEANING_WORDS) -> "MeaningWords":
        ideas = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            forms = comparable_words(line.partition("#")[0])
            ideas.update({form: forms[0] for form in forms})
        return cls(ideas)

    def idea(self, word: str) -> str | None:
        """The idea a word (as comparable_words gives it) stands for, if any."""
        for cut in range(len(word)):
            idea = self._ideas.get(word[cut:])
            prefix = _SHORT_PREFIX if len(word) - cut <= 2 else _PREFIX
            if idea is not None and prefix.fullmatch(word[:cut]):
                return idea
        return None

    def ideas(self, words: Iterable[str]) -> list[str]:
        return [idea for word in words if (idea := self.idea(word)) is not None]
