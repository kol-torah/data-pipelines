"""One short lesson end to end on the real models (m1-transcripts-plan.md §10). Marked
`gpu` and skipped by default: `uv run pytest -m gpu`. Needs CUDA, the HF token and
lesson 1778's file in the local cache (2 min 20 s, held as `short`, so the pipeline
itself never processes it)."""

import pytest
import torch
from inmemory import transcribe_lesson
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.db import AudioFile
from data_pipelines.processing.audio import decode
from data_pipelines.processing.diarization import DiarizationParams, Diarizer
from data_pipelines.processing.postprocess import status_of
from data_pipelines.processing.transcription import Transcriber, clip_seed

LESSON = 1778

pytestmark = pytest.mark.gpu


def test_diarize_and_transcribe_a_short_lesson() -> None:
    if not torch.cuda.is_available():
        pytest.skip("no CUDA")
    settings = get_settings()
    with Session(create_engine(settings.database_url())) as session:
        audio_file = session.scalars(select(AudioFile).where(AudioFile.lesson_id == LESSON)).one()
    path = settings.local_cache_dir / audio_file.storage_key
    if not path.exists():
        pytest.skip(f"{path} not cached")

    audio = decode(path)
    diarization = Diarizer(DiarizationParams(model_id=settings.audio.diarization_model), settings.hf_token.get_secret_value()).run(audio)
    assert diarization.turns and diarization.decoded_duration_ms == audio.duration_ms

    name = settings.audio.transcription_efforts[0]
    transcriber = Transcriber(settings.audio.transcription_configs[name])
    transcript = transcribe_lesson(
        audio,
        diarization.turns,
        config_name=name,
        transcriber=transcriber,
        fallback_name=name,  # no second model in this test
        fallback=lambda: transcriber,
        thresholds=settings.audio.checks,
        seed=clip_seed(LESSON, audio_file.content_hash),
    )
    assert transcript.segments
    assert all(w.end_ms - w.start_ms <= 30_000 for w in transcript.windows)
    assert all(0 <= s.start_ms <= s.end_ms <= audio.duration_ms for s in transcript.segments)
    status = status_of(transcript, diarization.turns, settings.audio.checks)
    assert status.value in ("passed", "flagged"), transcript.clip_checks
