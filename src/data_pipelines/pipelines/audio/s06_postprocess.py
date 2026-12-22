"""Stage 6, the part without a model: post-processing (m1-transcripts-plan.md §5.6). Run
through run.py. Makes each lesson's transcript from what the models said, or asks for
sections to be transcribed again with more effort."""

import traceback

from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import Stage
from data_pipelines.pipelines.audio.passes import PassSummary, now, run_pass
from data_pipelines.pipelines.audio.progress import RunTracker
from data_pipelines.pipelines.audio.state import Attempt, LessonJob, record_failure
from data_pipelines.pipelines.audio.transcription_state import (
    PostprocessJob,
    PostprocessParams,
    load_raw,
    record_postprocessed,
)
from data_pipelines.processing.postprocess import Postprocessed, postprocess


def postprocess_pass(
    session: Session,
    work: list[PostprocessJob],
    audio_settings: AudioSettings,
    *,
    config_name: str,
    activate: bool,
    git_sha: str,
    git_dirty: bool,
    quiet: bool = False,
    tracker: RunTracker | None = None,
) -> PassSummary:
    if not work:
        return PassSummary()
    by_lesson = {w.job.lesson_id: w for w in work}
    started = now()  # of the lesson in progress, for the record if it fails

    def params_of(item: PostprocessJob) -> PostprocessParams:
        return PostprocessParams(thresholds=audio_settings.checks, max_effort=item.max_effort)

    def process(job: LessonJob) -> str:
        nonlocal started
        started = now()
        item = by_lesson[job.lesson_id]
        whole, retries, turns = load_raw(session, item)
        done = postprocess(whole, retries, turns, audio_settings.checks, max_effort=item.max_effort)
        row = record_postprocessed(
            session, item, done, params_of(item), Attempt(started, now(), git_sha, git_dirty), activate=activate
        )
        if done.requests:
            return f"asks for {len(done.requests)} sections again"
        return _describe(done) + ("" if row else ", unchanged")

    def on_failure(job: LessonJob, error: BaseException) -> None:
        record_failure(
            session,
            job.lesson_id,
            Stage.POSTPROCESS,
            config_name,
            params_of(by_lesson[job.lesson_id]).model_dump(mode="json"),
            Attempt(started, now(), git_sha, git_dirty),
            None,
            "".join(traceback.format_exception(error)),
        )

    return run_pass("postprocess", [w.job for w in work], process, on_failure, quiet=quiet, tracker=tracker)


def _describe(done: Postprocessed) -> str:
    transcript = done.transcript
    marked = len({c.window for c in transcript.window_checks if not c.resolved})
    unmatched = sum(not c.matched for c in transcript.clip_checks)
    offsets = [abs(c.expected_offset_ms) for c in transcript.clip_checks if c.expected_offset_ms is not None]
    worst = f"{max(offsets) / 1000:.1f} s" if offsets else "-"
    return (
        f"{done.status.value} ({len(transcript.windows)} windows, {marked} marked, "
        f"worst clip {worst}{f', {unmatched} clip not found' if unmatched else ''})"
    )
