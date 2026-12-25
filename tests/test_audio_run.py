"""A run over lessons (pipelines/audio/run.py, s05_transcribe.py), with stand-in models."""

import argparse
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from conftest import Catalogue
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_audio_state import output

from data_pipelines.config import AudioSettings
from data_pipelines.db import Diarization, Lesson, LessonHold, StageRun, StageRunStatus, Transcription
from data_pipelines.pipelines.audio import run, s05_transcribe
from data_pipelines.pipelines.audio.progress import FinishedLesson, RunState, RunTracker
from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams
from data_pipelines.processing.transcript import RawSegment
from data_pipelines.processing.transcription_config import TranscriptionConfig

SENTENCE = "השואל שואל אם מותר להדליק נרות חנוכה אחרי השקיעה ביום שישי"
Say = Callable[[], str]


def good() -> str:
    return SENTENCE


def broken() -> str:
    raise RuntimeError("out of memory")


@pytest.fixture
def go(db: Session, monkeypatch: pytest.MonkeyPatch) -> Callable[..., RunState]:
    """Runs the pipeline over 20 s lessons. `models`: what each configuration says for any
    section. `diarizer` fails if told to."""
    audio = DecodedAudio(waveform=torch.full((1, 20 * SAMPLE_RATE), 0.1))
    monkeypatch.setattr(s05_transcribe, "cached_audio", lambda job, root: Path("unused"))
    monkeypatch.setattr(s05_transcribe, "decode", lambda path: audio)

    def start(
        lessons: list[Lesson], models: dict[str, Say], *, diarizer: Say = good, retry_failed: bool = False, limit: int | None = None
    ) -> RunState:
        class StandInDiarizer:
            def __init__(self, params: DiarizationParams, hf_token: str) -> None:
                self.params = params

            def run(self, audio: DecodedAudio, on_progress: Callable[[str, int, int], None]) -> DiarizationOutput:
                on_progress("segmentation", 1, 2)
                diarizer()
                return output()

        class StandInTranscriber:
            device = "cpu"

            def __init__(self, config: TranscriptionConfig, hf_token: str) -> None:
                self.config = config

            def transcribe(self, clips: list[np.ndarray]) -> Iterator[list[RawSegment]]:
                for clip in clips:
                    yield [RawSegment(0, round(len(clip) * 1000 / SAMPLE_RATE), models[self.config.model_id]())]

        monkeypatch.setattr(s05_transcribe, "Diarizer", StandInDiarizer)
        monkeypatch.setattr(s05_transcribe, "Transcriber", StandInTranscriber)
        settings = SimpleNamespace(
            audio=AudioSettings(
                series=["s"],
                diarization_model="d",
                transcriptions=list(models),
                transcription_configs={name: TranscriptionConfig(model_id=name, beam_size=1) for name in models},
            ),
            local_cache_dir=Path("unused"),
            hf_token=SimpleNamespace(get_secret_value=lambda: "unused"),
        )
        args = argparse.Namespace(
            lesson=[x.id for x in lessons], series=None, all=False, limit=limit, order="newest", retry_failed=retry_failed
        )
        # record_failure rolls back; keep the catalogue.
        db.commit()
        tracker = RunTracker("test", path=None)
        try:
            run.run_lessons(run.select_work(args, settings, db), settings, db, tracker)  # type: ignore[arg-type]
        finally:
            state = tracker.state
        return state

    return start


def test_plan_writes_nothing(db: Session, catalogue: Catalogue, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    short = catalogue.lesson(catalogue.series("s"), duration_s=100)
    db.commit()
    audio = AudioSettings(
        series=["s"], diarization_model="d", transcriptions=["a"], transcription_configs={"a": TranscriptionConfig(model_id="a", beam_size=1)}
    )
    monkeypatch.setattr(run, "get_settings", lambda: SimpleNamespace(audio=audio, database_url=lambda: "postgresql://"))
    monkeypatch.setattr(run, "audio_lock", lambda engine: nullcontext())
    monkeypatch.setattr(run, "Session", lambda engine, expire_on_commit: nullcontext(db))
    for argv, holds in ((["run", "--plan"], 0), (["run"], 1)):
        monkeypatch.setattr("sys.argv", argv)
        run.main()
        assert f"{short.id}" in capsys.readouterr().out
        assert db.scalar(select(func.count()).select_from(LessonHold)) == holds


def said(db: Session) -> list[str]:
    return list(db.scalars(select(Transcription.config_name).order_by(Transcription.id)))


@pytest.fixture
def lessons(catalogue: Catalogue) -> list[Lesson]:
    series = catalogue.series("s")
    return [catalogue.lesson(series) for _ in range(7)]


def test_a_lesson_is_diarized_then_transcribed_by_each_model(db: Session, lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    state = go(lessons[:2], {"a": good, "b": good})
    assert (state.lessons_done, state.lessons_failed, state.remaining_s) == (2, 0, 0)
    # Lesson by lesson, not model by model.
    assert said(db) == ["a", "b", "a", "b"]
    assert state.recent[0].ok and state.recent[0].note.startswith("1 speakers")

    # Again: nothing to do, nothing written.
    runs = db.scalar(select(func.count()).select_from(StageRun))
    assert go(lessons[:2], {"a": good, "b": good}).lessons_total == 0
    assert db.scalar(select(func.count()).select_from(StageRun)) == runs


def test_a_new_model_does_only_what_is_missing(db: Session, lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    go(lessons[:1], {"a": good})
    go(lessons[:1], {"a": good, "b": good})
    assert said(db) == ["a", "b"]
    assert db.scalar(select(func.count()).select_from(Diarization)) == 1


def test_a_failing_model_does_not_stop_the_other(db: Session, lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    state = go(lessons[:2], {"a": broken, "b": good})
    assert (state.lessons_done, state.lessons_failed) == (0, 2)
    assert "transcribe: a" in state.recent[0].note and "out of memory" in state.recent[0].note
    assert said(db) == ["b", "b"]
    # Left alone until asked, then taken up again.
    assert go(lessons[:2], {"a": good, "b": good}).lessons_total == 0
    assert go(lessons[:2], {"a": good, "b": good}, retry_failed=True).lessons_done == 2
    assert said(db) == ["b", "b", "a", "a"]


def test_without_diarization_nothing_is_transcribed(db: Session, lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    state = go(lessons[:1], {"a": good}, diarizer=broken)
    assert state.lessons_failed == 1 and said(db) == []
    [failed] = db.scalars(select(StageRun))
    assert failed.status == StageRunStatus.FAILED and "out of memory" in (failed.error or "")


def test_five_failures_in_a_row_stop_the_run(db: Session, lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    with pytest.raises(run.RunAborted):
        go(lessons, {"a": broken})
    assert db.scalar(select(func.count(StageRun.lesson_id.distinct())).where(StageRun.status == StageRunStatus.FAILED)) == 5


def test_limit(lessons: list[Lesson], go: Callable[..., RunState]) -> None:
    assert go(lessons, {"a": good}, limit=3).lessons_done == 3
    assert go(lessons, {"a": good}).lessons_done == 4


def test_series_bars_count_what_earlier_runs_did(
    db: Session, catalogue: Catalogue, lessons: list[Lesson], go: Callable[..., RunState], monkeypatch: pytest.MonkeyPatch
) -> None:
    done, half = catalogue.lesson(catalogue.series("done")), lessons[:3]
    go([done, half[0]], {"a": good})
    seen: list[list[tuple[str, float, float | None]]] = []
    finish = run.Bars.finish_lesson

    def watch(bars: run.Bars, finished: FinishedLesson) -> None:
        finish(bars, finished)
        seen.append([(t.description.strip(), t.completed, t.total) for t in bars._progress.tasks])

    monkeypatch.setattr(run.Bars, "finish_lesson", watch)
    go([done, *half], {"a": good}, limit=1)
    go([done, *half], {"a": good})
    slug = half[0].series.slug
    assert seen == [
        [("All series", 1, 2), (slug, 2, 3)],
        [("All series", 2, 2), (slug, 3, 3)],
    ]
