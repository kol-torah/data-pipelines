"""Stage 5: diarization pass (m1-transcripts-plan.md §5.2). Run through run.py.

Loads the model once, then for each lesson: fetch the file if the cache lacks it, decode
it (processing/audio.py), diarize, and store the result as the lesson's active
diarization, with its stage run. A failure is a failed stage run.
"""

import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import Stage
from data_pipelines.pipelines.audio.passes import PassSummary, cached_audio, now, run_pass
from data_pipelines.pipelines.audio.progress import RunTracker
from data_pipelines.pipelines.audio.state import Attempt, LessonJob, record_diarization, record_failure
from data_pipelines.processing.audio import decode
from data_pipelines.processing.diarization import DiarizationParams, Diarizer


@dataclass
class _Current:
    """What the failure handler needs to know about the lesson in progress."""

    started_at: datetime | None = None
    decoded_ms: int | None = None


def diarize_pass(
    session: Session,
    jobs: list[LessonJob],
    audio_settings: AudioSettings,
    *,
    hf_token: str,
    cache_root: Path,
    git_sha: str,
    git_dirty: bool,
    quiet: bool = False,
    tracker: RunTracker | None = None,
) -> PassSummary:
    if not jobs:
        print("diarize: nothing to do")
        return PassSummary()
    params = DiarizationParams(model_id=audio_settings.diarization_model)
    print(f"diarize: loading {params.model_id}")
    diarizer = Diarizer(params, hf_token)
    current = _Current()

    def process(job: LessonJob) -> str:
        started = current.started_at = now()
        current.decoded_ms = None
        audio = decode(cached_audio(job, cache_root))
        current.decoded_ms = audio.duration_ms
        output = diarizer.run(audio)
        record_diarization(session, job, output, Attempt(started, now(), git_sha, git_dirty))
        return f"{len({t.speaker for t in output.turns})} speakers"

    def on_failure(job: LessonJob, error: BaseException) -> None:
        attempt = Attempt(current.started_at or now(), now(), git_sha, git_dirty)
        record_failure(
            session,
            job.lesson_id,
            Stage.DIARIZE,
            None,
            params.model_dump(mode="json"),
            attempt,
            current.decoded_ms,
            "".join(traceback.format_exception(error)),
        )

    return run_pass("diarize", jobs, process, on_failure, quiet=quiet, tracker=tracker)
