"""Where the test keeps things (plan §7): texts and runs in data/, which git ignores;
Claude's references and Itay's marks in evaluation/qa/splitting/."""

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from data_pipelines.config import REPO_ROOT
from data_pipelines.splitting.items import Item, LineRange
from data_pipelines.splitting.marks import LessonMarks
from data_pipelines.splitting.settings import ModelSetting
from data_pipelines.splitting.text import LessonText
from data_pipelines.splitting.windows import Window


class Attempt(BaseModel):
    """One call to a model."""

    # Why the reply couldn't be used; empty if it could.
    problems: list[str]
    elapsed_s: float
    input_tokens: int
    output_tokens: int
    # As priced when the call was made. Zero for a local model.
    cost_usd: float
    # The provider's reply as it came. Each provider has its own shape.
    raw: dict[str, Any]


class WindowRun(BaseModel):
    window: Window
    attempts: list[Attempt]
    # None when no attempt gave a usable reply.
    items: list[Item] | None


class Run(BaseModel):
    """One lesson, divided once with one setting."""

    run_id: str
    lesson_id: int
    text_id: str
    setting_name: str
    setting: ModelSetting
    # Which text of the instructions. None: a run of 2026-12-24 before this was kept.
    instructions: str | None = None
    created_at: datetime
    windows: list[WindowRun]
    items: list[Item]


class Reference(BaseModel):
    """A division made by reading, to compare the models with (plan §5)."""

    text_id: str
    items: list[Item]
    # Places the reader wasn't sure about, for Itay to decide.
    doubts: list["Doubt"]


class Doubt(BaseModel):
    lines: LineRange
    why: str


class Store:
    def __init__(self, data: Path, evaluation: Path) -> None:
        self._data = data
        self._evaluation = evaluation

    @classmethod
    def default(cls) -> "Store":
        return cls(REPO_ROOT / "data" / "splitting", REPO_ROOT / "evaluation" / "qa" / "splitting")

    def save_text(self, text: LessonText) -> Path:
        return _write(self._data / "texts" / f"{text.text_id}.json", text)

    def text(self, text_id: str) -> LessonText:
        return _read(self._data / "texts" / f"{text_id}.json", LessonText)

    def save_run(self, run: Run) -> Path:
        return _write(self._data / "runs" / str(run.lesson_id) / f"{run.run_id}.json", run)

    def runs(self, lesson_id: int) -> list[Run]:
        """Oldest first."""
        files = (self._data / "runs" / str(lesson_id)).glob("*.json")
        return sorted((_read(f, Run) for f in files), key=lambda run: run.created_at)

    def reference(self, lesson_id: int) -> Reference | None:
        path = self._evaluation / "references" / f"{lesson_id}.json"
        return _read(path, Reference) if path.exists() else None

    def marks(self, lesson_id: int) -> LessonMarks:
        path = self._evaluation / "reviews" / f"{lesson_id}.json"
        return _read(path, LessonMarks) if path.exists() else LessonMarks()

    def save_marks(self, lesson_id: int, marks: LessonMarks) -> Path:
        return _write(self._evaluation / "reviews" / f"{lesson_id}.json", marks)

    def lesson_ids(self) -> list[int]:
        """Lessons with a run or a reference."""
        ids = {int(d.name) for d in (self._data / "runs").glob("*") if any(d.glob("*.json"))}
        return sorted(ids | {int(f.stem) for f in (self._evaluation / "references").glob("*.json")})


def _write(path: Path, value: BaseModel) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Whole or not at all: the page reads these while a run is writing.
    unfinished = path.with_suffix(".tmp")
    unfinished.write_text(value.model_dump_json(indent=1), encoding="utf-8")
    return unfinished.replace(path)


def _read[T: BaseModel](path: Path, shape: type[T]) -> T:
    return shape.model_validate_json(path.read_text(encoding="utf-8"))
