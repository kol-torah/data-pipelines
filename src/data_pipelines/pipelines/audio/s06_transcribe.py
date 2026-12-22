"""Stage 6, the model part: transcription at one effort (m1-transcripts-plan.md §5.3,
§5.6). Run through run.py.

At effort 1 a job is a whole lesson; above it, the sections post-processing asked for.
Everything the model says is stored as it came. s06_postprocess.py makes the transcript.
"""

import traceback
from pathlib import Path

from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import Diarization, Stage
from data_pipelines.pipelines.audio.passes import PassSummary, cached_audio, now, run_pass
from data_pipelines.pipelines.audio.progress import RunTracker
from data_pipelines.pipelines.audio.state import Attempt, LessonJob, record_failure
from data_pipelines.pipelines.audio.transcription_state import TranscriptionJob, record_transcription
from data_pipelines.processing.audio import decode
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcription import Transcriber, clip_seed, transcribe_sections, transcribe_whole


class Transcribers:
    """The models of a run, each loaded when first needed and kept: the loop comes back
    to them."""

    def __init__(self, audio_settings: AudioSettings) -> None:
        self._configs = audio_settings.transcription_configs
        self._loaded: dict[str, Transcriber] = {}

    def get(self, config_name: str) -> Transcriber:
        if config_name not in self._loaded:
            config = self._configs[config_name]
            print(f"loading {config_name}: {config.model_id} (beam {config.beam_size})")
            self._loaded[config_name] = Transcriber(config)
        return self._loaded[config_name]


def transcribe_pass(
    session: Session,
    work: list[TranscriptionJob],
    audio_settings: AudioSettings,
    transcribers: Transcribers,
    *,
    config_name: str,
    effort: int,
    cache_root: Path,
    git_sha: str,
    git_dirty: bool,
    quiet: bool = False,
    tracker: RunTracker | None = None,
) -> PassSummary:
    if not work:
        return PassSummary()
    transcriber = transcribers.get(config_name)
    by_lesson = {w.job.lesson_id: w for w in work}
    # Of the lesson in progress, for the record if it fails.
    started = now()
    decoded_ms: int | None = None

    def process(job: LessonJob) -> str:
        nonlocal started, decoded_ms
        started, decoded_ms = now(), None
        item = by_lesson[job.lesson_id]
        audio = decode(cached_audio(job, cache_root))
        decoded_ms = audio.duration_ms
        if item.whole_id is None:
            diarization = session.get_one(Diarization, item.diarization_id)
            raw = transcribe_whole(
                audio,
                DiarizationOutput.model_validate(diarization.result).turns,
                config_name=config_name,
                transcriber=transcriber,
                thresholds=audio_settings.checks,
                seed=clip_seed(job.lesson_id, job.content_hash),
            )
        else:
            raw = transcribe_sections(
                audio, item.requests, config_name=config_name, transcriber=transcriber, effort=effort
            )
        record_transcription(session, item, raw, Attempt(started, now(), git_sha, git_dirty))
        return f"{len(raw.sections)} sections"

    def on_failure(job: LessonJob, error: BaseException) -> None:
        record_failure(
            session,
            job.lesson_id,
            Stage.TRANSCRIBE,
            config_name,
            transcriber.config.model_dump(mode="json"),
            Attempt(started, now(), git_sha, git_dirty),
            decoded_ms,
            "".join(traceback.format_exception(error)),
        )

    label = f"transcribe[{config_name}]" + (f" effort {effort}" if effort > 1 else "")
    return run_pass(label, [w.job for w in work], process, on_failure, quiet=quiet, tracker=tracker)
