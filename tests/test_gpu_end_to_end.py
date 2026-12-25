"""One short lesson end to end on the real models (documents/pipelines/audio.md). Marked
`gpu` and skipped by default: `uv run pytest -m gpu`. Needs CUDA, the HF token and
lesson 1778's file in the local cache (2 min 20 s, held as `short`, so the pipeline
itself never processes it)."""

import pytest
import torch
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.db import AudioFile
from data_pipelines.processing.audio import decode
from data_pipelines.processing.diarization import DiarizationParams, Diarizer
from data_pipelines.processing.transcript_checks import check
from data_pipelines.processing.transcription import Transcriber, clip_seed, transcribe_lesson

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

    for name in settings.audio.transcriptions:
        progress: list[tuple[int, int]] = []
        raw = transcribe_lesson(
            audio,
            diarization.turns,
            config_name=name,
            transcriber=Transcriber(settings.audio.transcription_configs[name], settings.hf_token.get_secret_value()),
            thresholds=settings.audio.checks,
            seed=clip_seed(LESSON, audio_file.content_hash),
            on_progress=lambda done, total: progress.append((done, total)),
        )
        assert progress[0][0] == 0 and progress[-1] == (len(raw.sections), len(raw.sections))
        assert all(w.end_ms - w.start_ms <= 30_000 for w in raw.windows)
        assert raw.segments() and all(0 <= s.start_ms <= s.end_ms <= audio.duration_ms for s in raw.segments())
        assert check(raw, settings.audio.checks).problems(settings.audio.checks) == []
