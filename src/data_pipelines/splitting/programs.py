"""What a program is like, for the model, and how it announces a new caller, for code
(evaluation/qa/programs.toml, plan §2.1)."""

import re
import tomllib
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

from data_pipelines.config import REPO_ROOT
from data_pipelines.splitting.text import Line

PROGRAMS = REPO_ROOT / "evaluation" / "qa" / "programs.toml"


class Program(BaseModel):
    description: str
    # A regular expression; matches a line that announces a caller.
    caller: str
    # Almost every caller is announced this way, so the text can be cut there.
    reliable: bool

    def announcements(self, lines: Sequence[Line]) -> list[Line]:
        """One per caller: a phrase split over two lines, or said twice, counts once."""
        pattern, found = re.compile(self.caller), []
        for line in lines:
            said = pattern.search(line.text) or (line.other and pattern.search(line.other))
            if said and (not found or line.start_ms - found[-1].start_ms > 8_000):
                found.append(line)
        return found


@lru_cache
def load_programs(path: Path = PROGRAMS) -> dict[str, Program]:
    """By series slug."""
    with path.open("rb") as f:
        return {slug: Program.model_validate(program) for slug, program in tomllib.load(f).items()}
