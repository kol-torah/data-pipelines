"""Dividing whole series unattended (splitting/run.py, `split --series`)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from data_pipelines.splitting import run
from data_pipelines.splitting.prompt import Transcripts
from data_pipelines.splitting.settings import ModelSetting
from data_pipelines.splitting.store import Run, Store
from data_pipelines.splitting.text import LessonText, Line

SETTING = "qwen4_q8"


@pytest.fixture
def store(tmp_path: Path) -> Store:
    return Store(tmp_path / "data", tmp_path / "evaluation")


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The lessons the model was asked about. Lessons from 100 on fail."""
    seen: list[int] = []

    def text(db: Session, lesson_id: int, settings: object) -> tuple[LessonText, Transcripts]:
        line = Line(number=1, start_ms=0, end_ms=1000, speaker="S1", text=f"שלום {lesson_id}")
        return (
            LessonText(
                lesson_id=lesson_id, series_slug="r-butbul-sichat-hulin", main="a", second=None, lines=[line]
            ),
            Transcripts(main=[], second=[]),
        )

    def divide(text: LessonText, program: object, name: str, setting: ModelSetting, *rest: object) -> Run:
        seen.append(text.lesson_id)
        if text.lesson_id >= 100:
            raise RuntimeError("boom")
        return Run(
            run_id="r", lesson_id=text.lesson_id, text_id=text.text_id, setting_name=name, setting=setting,
            instructions=run.instructions_id(), created_at=datetime.now(UTC), windows=[], items=[],
        )  # fmt: skip

    monkeypatch.setattr(run, "lesson_text", text)
    monkeypatch.setattr(run, "split_lesson", divide)
    return seen


def test_goes_on_after_a_failure_and_skips_what_is_done(store: Store, asked: list[int]) -> None:
    run.split(Session(), store, SETTING, [1, 100, 2], only_new=True)
    assert asked == [1, 100, 2]
    asked.clear()
    run.split(Session(), store, SETTING, [3, 1, 100, 2], only_new=True)
    assert asked == [3, 100]


def test_stops_when_every_lesson_fails(store: Store, asked: list[int]) -> None:
    with pytest.raises(SystemExit):
        run.split(Session(), store, SETTING, list(range(100, 120)), only_new=True)
    assert len(asked) == run.MAX_CONSECUTIVE_FAILURES
