"""The run loop end to end (pipelines/audio/run.py), with stand-in models: transcribe,
post-process, transcribe what was asked for at each effort, until nothing is asked."""

import argparse
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from conftest import Catalogue
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_audio_state import ATTEMPT, job, output

from data_pipelines.config import AudioSettings
from data_pipelines.db import EffortRequest, Lesson, StageRun, Transcript, Transcription
from data_pipelines.pipelines.audio import run, s06_transcribe
from data_pipelines.pipelines.audio.progress import RunTracker
from data_pipelines.pipelines.audio.state import record_diarization
from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio
from data_pipelines.processing.transcript import RawSegment, WindowedTranscript
from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn

GOOD = "השואל שואל אם מותר להדליק נרות חנוכה אחרי השקיעה ביום שישי"
CLIP_MS = CheckThresholds().clip_ms
Say = Callable[[], str]


def loop() -> str:
    return "אה, " * 30


def good() -> str:
    return GOOD


@pytest.fixture
def pipeline(db: Session, catalogue: Catalogue, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Lesson]:
    """Runs the pipeline over one 20 s lesson. `models`: what each configuration, by
    effort, says for any window or gap."""
    lesson = catalogue.lesson(catalogue.series("s"))
    turns = [DiarizationTurn(start_ms=0, end_ms=20_000, speaker="A")]
    record_diarization(db, job(db, lesson), output().model_copy(update={"turns": turns}), ATTEMPT)
    audio = DecodedAudio(waveform=torch.full((1, 20 * SAMPLE_RATE), 0.1))
    monkeypatch.setattr(s06_transcribe, "cached_audio", lambda job, root: Path("unused"))
    monkeypatch.setattr(s06_transcribe, "decode", lambda path: audio)

    def go(models: dict[str, Say], **options: object) -> Lesson:
        class StandIn:
            device = "cpu"

            def __init__(self, config: TranscriptionConfig) -> None:
                self.config = config

            def transcribe(self, clips: list[np.ndarray]) -> list[list[RawSegment]]:
                lengths = [round(len(c) * 1000 / SAMPLE_RATE) for c in clips]
                # Too few words in a clip to prove anything: these tests aren't about timing.
                return [
                    [RawSegment(0, ms, "כן" if ms == CLIP_MS else models[self.config.model_id]())] for ms in lengths
                ]

        monkeypatch.setattr(s06_transcribe, "Transcriber", StandIn)
        audio_settings = AudioSettings(
            series=["s"],
            diarization_model="d",
            transcription_efforts=list(models),
            transcription_configs={name: TranscriptionConfig(model_id=name, beam_size=1) for name in models},
        )
        settings = SimpleNamespace(
            audio=audio_settings,
            local_cache_dir=Path("unused"),
            hf_token=SimpleNamespace(get_secret_value=lambda: "unused"),
        )
        defaults: dict[str, object] = {
            "lesson": [lesson.id], "manifest": None, "series": None, "limit": None, "stage": None, "effort": None,
            "retry_failed": False, "force": False, "order": "newest", "config": None, "no_activate": False, "quiet": True,
        }  # fmt: skip
        args = argparse.Namespace(**(defaults | options))
        efforts = audio_settings.efforts_for(next(iter(models)))
        run._run(args, settings, efforts, db, RunTracker("test", path=None))  # type: ignore[arg-type]
        return lesson

    return go


def efforts_used(db: Session) -> list[int]:
    return list(db.scalars(select(Transcription.effort).order_by(Transcription.id)))


def text(db: Session) -> str:
    row = db.scalars(select(Transcript).where(Transcript.is_active)).one()
    return " ".join(s.text for s in WindowedTranscript.model_validate(row.result).segments)


def test_a_good_lesson_never_meets_the_second_model(db: Session, pipeline: Callable[..., Lesson]) -> None:
    pipeline({"a": good, "b": loop})
    assert efforts_used(db) == [1]
    assert text(db) == GOOD


def test_the_loop_climbs_three_efforts_and_ends(db: Session, pipeline: Callable[..., Lesson]) -> None:
    pipeline({"a": loop, "b": loop, "c": good})
    assert efforts_used(db)[:3] == [1, 2, 3]
    assert text(db) == GOOD
    assert db.scalars(select(EffortRequest).where(EffortRequest.done_run_id.is_(None))).all() == []

    # Again: nothing to do, nothing written.
    runs = db.scalar(select(func.count()).select_from(StageRun))
    pipeline({"a": loop, "b": loop, "c": good})
    assert db.scalar(select(func.count()).select_from(StageRun)) == runs


def test_the_loop_ends_when_no_effort_helps(db: Session, pipeline: Callable[..., Lesson]) -> None:
    pipeline({"a": loop, "b": loop, "c": loop})
    assert db.scalars(select(Transcript.check_status)).all() == ["flagged"]


def test_an_erroring_effort_still_leaves_a_transcript(db: Session, pipeline: Callable[..., Lesson]) -> None:
    def broken() -> str:
        raise RuntimeError("out of memory")

    # record_failure rolls back; keep the catalogue.
    db.commit()
    pipeline({"a": loop, "b": broken})
    assert efforts_used(db) == [1]
    assert db.scalars(select(Transcript)).one().is_active
    # Left alone until asked, then taken up again.
    pipeline({"a": loop, "b": good})
    assert efforts_used(db) == [1]
    pipeline({"a": loop, "b": good}, retry_failed=True)
    assert text(db) == GOOD


def test_stages_one_at_a_time(db: Session, pipeline: Callable[..., Lesson]) -> None:
    models = {"a": loop, "b": good}
    pipeline(models, stage="transcribe")
    assert efforts_used(db) == [1] and db.scalars(select(Transcript)).all() == []
    pipeline(models, stage="postprocess")
    assert efforts_used(db) == [1] and db.scalars(select(Transcript)).all() == []
    pipeline(models, stage="transcribe", effort=2)
    assert efforts_used(db) == [1, 2]
    # The plain command finishes what the stages left.
    pipeline(models)
    assert text(db) == GOOD
