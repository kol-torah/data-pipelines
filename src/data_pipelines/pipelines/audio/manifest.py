"""A manifest: a committed list of lessons to process together, each with the reason
it was chosen (m1-transcripts-plan.md §8.1). The pilot is one:

    [[episode]]
    lesson = 1886
    reason = "long Halichot Olam, 2019, low bitrate"
"""

import tomllib
from pathlib import Path

from pydantic import BaseModel


class ManifestEntry(BaseModel):
    lesson: int
    reason: str


class Manifest(BaseModel):
    episode: list[ManifestEntry]

    @property
    def lesson_ids(self) -> list[int]:
        return list(dict.fromkeys(entry.lesson for entry in self.episode))


def load_manifest(path: Path) -> Manifest:
    with path.open("rb") as f:
        return Manifest.model_validate(tomllib.load(f))
