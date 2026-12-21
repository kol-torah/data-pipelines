"""Stage 6: transcription pass (m1-transcripts-plan.md §5.3–§5.4). Run through run.py.

Loads the named configuration once (and the fallback only when a window first needs a
retry), then for each lesson: decode, window from its active diarization, transcribe,
check, and store the transcript with its check status, active unless told otherwise.
"""

import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import Diarization, Stage
from data_pipelines.pipelines.audio.passes import PassSummary, cached_audio, now, run_pass
from data_pipelines.pipelines.audio.state import (
    Attempt,
    LessonJob,
    TranscriptionJob,
    record_failure,
    record_transcript,
)
from data_pipelines.processing.audio import decode
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcription import Transcriber, clip_seed, status_of, transcribe_lesson


@dataclass
class _Current:
    started_at: datetime | None = None
    decoded_ms: int | None = None


def transcribe_pass(
    session: Session,
    work: list[TranscriptionJob],
    audio_settings: AudioSettings,
    *,
    config_name: str,
    activate: bool,
    cache_root: Path,
    git_sha: str,
    git_dirty: bool,
    quiet: bool = False,
) -> PassSummary:
    label = f"transcribe[{config_name}]"
    if not work:
        print(f"{label}: nothing to do")
        return PassSummary()
    config = audio_settings.transcription_configs[config_name]
    fallback_name = audio_settings.fallback_config
    thresholds = audio_settings.checks
    print(f"{label}: loading {config.model_id} (beam {config.beam_size})")
    transcriber = Transcriber(config)
    loaded: dict[str, Transcriber] = {}

    def fallback() -> Transcriber:
        if fallback_name not in loaded:
            fallback_config = audio_settings.transcription_configs[fallback_name]
            print(f"{label}: loading fallback {fallback_name} ({fallback_config.model_id})")
            loaded[fallback_name] = Transcriber(fallback_config)
        return loaded[fallback_name]

    by_lesson = {w.job.lesson_id: w for w in work}
    current = _Current()

    def process(job: LessonJob) -> None:
        started = current.started_at = now()
        current.decoded_ms = None
        item = by_lesson[job.lesson_id]
        diarization = session.get_one(Diarization, item.diarization_id)
        turns = DiarizationOutput.model_validate(diarization.result).turns
        audio = decode(cached_audio(job, cache_root))
        current.decoded_ms = audio.duration_ms
        transcript = transcribe_lesson(
            audio,
            turns,
            config_name=config_name,
            transcriber=transcriber,
            fallback_name=fallback_name,
            fallback=fallback,
            thresholds=thresholds,
            seed=clip_seed(job.lesson_id, job.content_hash),
        )
        status = status_of(transcript, turns, thresholds)
        record_transcript(session, item, transcript, status, Attempt(started, now(), git_sha, git_dirty), activate=activate)
        if not quiet:
            unresolved = len({c.window for c in transcript.window_checks if not c.resolved})
            off = [c.expected_offset_ms for c in transcript.clip_checks if c.expected_offset_ms is not None]
            print(
                f"  {job.lesson_id}: {status.value}; {len(transcript.windows)} windows, "
                f"{unresolved} unresolved; clip offsets {off} ms"
            )

    def on_failure(job: LessonJob, error: BaseException) -> None:
        record_failure(
            session,
            job.lesson_id,
            Stage.TRANSCRIBE,
            config_name,
            config.model_dump(mode="json"),
            Attempt(current.started_at or now(), now(), git_sha, git_dirty),
            current.decoded_ms,
            "".join(traceback.format_exception(error)),
        )

    return run_pass(label, [w.job for w in work], process, on_failure, quiet=quiet)
