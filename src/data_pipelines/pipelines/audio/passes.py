"""The loop both audio passes share (m1-transcripts-plan.md §6, from
audio-pipeline-plan.md §3–§5):

- one lesson at a time, each committed on its own, so an interruption loses one lesson;
- a failure is recorded and the pass goes on, until five in a row abort it (five in a
  row is the GPU, the disk or the code, not the audio);
- progress in audio seconds, with each lesson's realtime factor and a projected finish.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn, TimeRemainingColumn

from data_pipelines.pipelines.audio.state import LessonJob
from data_pipelines.pipelines.discover.storage import download_from_bucket

MAX_CONSECUTIVE_FAILURES = 5


@dataclass
class PassSummary:
    done: int = 0
    failed: int = 0
    aborted: bool = False
    audio_s: float = 0.0
    elapsed_s: float = 0.0


class PassAborted(Exception):
    pass


def now() -> datetime:
    return datetime.now(UTC)


def cached_audio(job: LessonJob, cache_root: Path) -> Path:
    """The lesson's stored file in the local cache, fetched from the bucket first if the
    cache doesn't have it. Downloaded under a temporary name, so an interrupted fetch
    never leaves a partial file where a whole one is expected."""
    path = cache_root / job.storage_key
    if not path.exists():
        partial = path.with_name(path.name + ".partial")
        download_from_bucket(job.storage_key, partial)
        partial.rename(path)
    return path


def run_pass(
    label: str,
    jobs: list[LessonJob],
    process: Callable[[LessonJob], None],
    on_failure: Callable[[LessonJob, BaseException], None],
    *,
    quiet: bool = False,
) -> PassSummary:
    """`process` does and records one lesson; `on_failure` records its failure."""
    summary = PassSummary()
    consecutive = 0
    total_s = sum(job.duration_s for job in jobs)
    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed:,.0f}/{task.total:,.0f} s audio"),
        TimeElapsedColumn(),
        TextColumn("eta"),
        TimeRemainingColumn(),
    ) as progress:
        task = progress.add_task(f"{label} {len(jobs)}", total=total_s)
        for job in jobs:
            started = now()
            try:
                process(job)
            except KeyboardInterrupt:
                raise
            except Exception as error:  # noqa: BLE001 — recorded, and the pass goes on
                on_failure(job, error)
                summary.failed += 1
                consecutive += 1
                progress.console.print(f"{label} {job.lesson_id} ({job.series_slug}) FAILED: {error!r}")
                if consecutive >= MAX_CONSECUTIVE_FAILURES:
                    summary.aborted = True
                    progress.console.print(f"{label}: {consecutive} failures in a row, stopping")
                    break
            else:
                consecutive = 0
                summary.done += 1
                elapsed = (now() - started).total_seconds()
                summary.audio_s += job.duration_s
                summary.elapsed_s += elapsed
                if not quiet:
                    progress.console.print(
                        f"{label} {job.lesson_id} ({job.series_slug}): {job.duration_s / 60:.0f} min "
                        f"in {elapsed:.0f} s, {job.duration_s / max(elapsed, 1e-9):.0f}x realtime"
                    )
            progress.advance(task, job.duration_s)
    rate = f", {summary.audio_s / summary.elapsed_s:.0f}x realtime overall" if summary.elapsed_s else ""
    print(f"{label}: {summary.done} done, {summary.failed} failed{rate}")
    return summary
