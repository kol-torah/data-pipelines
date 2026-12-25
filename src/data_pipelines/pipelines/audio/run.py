"""Audio pipeline: eligibility, then diarization and every transcription, lesson by lesson,
one series after another (documents/pipelines/audio.md).

    uv run python -m data_pipelines.pipelines.audio.run                  # the Q&A series ([audio] series)
    uv run python -m data_pipelines.pipelines.audio.run --all            # every series
    uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
    uv run python -m data_pipelines.pipelines.audio.run --lesson 13 --lesson 1886
    uv run python -m data_pipelines.pipelines.audio.run --plan           # only say how much there is to do

Resumable: what is done is what has rows. Stop it with Ctrl-C at any time and run the same
command again; the step in progress is lost, nothing else. One run at a time (an advisory
lock).
"""

import argparse
import sys
from dataclasses import dataclass

from rich.markup import escape
from rich.progress import Progress, TaskID, TextColumn
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from data_pipelines.config import Settings, get_settings
from data_pipelines.db import Series
from data_pipelines.git_info import current_git_sha, is_git_dirty
from data_pipelines.pipelines.audio.progress import (
    FinishedLesson,
    RunStatus,
    RunTracker,
    format_duration,
    progress_line,
    step_names,
)
from data_pipelines.pipelines.audio.s04_eligibility import print_report, run_eligibility
from data_pipelines.pipelines.audio.state import (
    AnotherRunActive,
    LessonWork,
    Order,
    audio_lock,
    check_explicit,
    jobs_for,
    work_for,
)
from data_pipelines.progress import label, make_progress

# Five in a row is the GPU, the disk or the code, not the audio.
MAX_CONSECUTIVE_FAILURES = 5


class RunAborted(Exception):
    pass


@dataclass
class SeriesCount:
    # Every lesson selected, and those that still need something.
    lessons: int = 0
    to_do: int = 0


@dataclass(frozen=True)
class Selection:
    work: list[LessonWork]
    # By slug, in the order they are done. What earlier runs finished counts too, and what
    # --limit leaves for later is still to do.
    series: dict[str, SeriesCount]


class Bars:
    """All series, the lessons of the one in progress, the lesson, and its current step."""

    def __init__(self, progress: Progress, tracker: RunTracker, series: dict[str, SeriesCount]) -> None:
        self._progress = progress
        self._tracker = tracker
        self._series = series
        self._all = progress.add_task(label("All series"), total=len(series), completed=self._series_done(), note="")
        self._slug: str | None = None
        self._one: TaskID | None = None
        self._lesson: TaskID | None = None
        self._step: TaskID | None = None
        self._step_label = ""

    def _series_done(self) -> int:
        return sum(count.to_do == 0 for count in self._series.values())

    def start_lesson(self, work: LessonWork) -> None:
        job = work.job
        if job.series_slug != self._slug:
            if self._one is not None:
                self._progress.remove_task(self._one)
            count = self._series[job.series_slug]
            self._slug = job.series_slug
            self._one = self._progress.add_task(
                label(f" {job.series_slug}"), total=count.lessons, completed=count.lessons - count.to_do, note="lessons"
            )
        self._lesson = self._progress.add_task(
            label(f"  {job.lesson_id}"), total=len(step_names(work)), note=f"{job.duration_s / 60:.0f} min of audio"
        )

    def update(self) -> None:
        current = self._tracker.state.current
        if current is None or self._lesson is None:
            return
        self._progress.update(self._lesson, completed=current.steps_done)
        if current.step != self._step_label or self._step is None:
            self._drop_step()
            if current.step is None:
                return
            # A new bar, so its clock starts again.
            self._step_label = current.step
            self._step = self._progress.add_task(label(f"   {current.step}"), total=current.step_total, note="")
        self._progress.update(self._step, completed=current.step_done, total=current.step_total)

    def finish_lesson(self, finished: FinishedLesson) -> None:
        self._drop_step()
        if self._lesson is not None:
            self._progress.remove_task(self._lesson)
            self._lesson = None
        self._series[finished.series_slug].to_do -= 1
        if self._one is not None:
            self._progress.advance(self._one)
        state = self._tracker.state
        self._progress.update(self._all, completed=self._series_done(), note=progress_line(state))
        outcome = "" if finished.ok else "FAILED: "
        self._progress.console.print(
            f"{state.lessons_done + state.lessons_failed}/{state.lessons_total} "
            f"{finished.lesson_id} ({finished.series_slug}): {finished.duration_s / 60:.0f} min in "
            f"{finished.elapsed_s:.0f} s · {outcome}{escape(finished.note)} · {progress_line(state)}",
            highlight=False,
        )

    def _drop_step(self) -> None:
        if self._step is not None:
            self._progress.remove_task(self._step)
        self._step, self._step_label = None, ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--lesson", type=int, action="append", help="this lesson (repeatable); may be of any series")
    which.add_argument("--series", action="append", help="the lessons of this series (repeatable)")
    which.add_argument("--all", action="store_true", help="the lessons of every series")
    parser.add_argument("--limit", type=int, help="at most this many lessons")
    parser.add_argument(
        "--order", choices=[o.value for o in Order], default=Order.NEWEST.value, help="within each series"
    )
    parser.add_argument("--retry-failed", action="store_true", help="also what failed the last time it was tried")
    parser.add_argument("--plan", action="store_true", help="say what there is to do, and stop")
    args = parser.parse_args()

    settings = get_settings()
    engine = create_engine(settings.database_url())
    try:
        with audio_lock(engine), Session(engine, expire_on_commit=False) as session:
            selection = select_work(args, settings, session)
            print_plan(selection)
            if args.plan:
                session.rollback()
                return
            # New holds.
            session.commit()
            if not selection.work:
                return
            # Written only once the lock is held: a second run, refused, must not
            # overwrite the first one's state.
            tracker = RunTracker(" ".join(sys.argv[1:]) or "Q&A series")
            try:
                run_lessons(selection, settings, session, tracker)
            except RunAborted as error:
                tracker.finish(RunStatus.ABORTED, str(error))
                raise SystemExit(str(error)) from error
            except KeyboardInterrupt:
                tracker.finish(RunStatus.STOPPED, "Ctrl-C")
                raise SystemExit("stopped; run the same command again to go on") from None
            except BaseException as error:
                tracker.finish(RunStatus.STOPPED, repr(error))
                raise
            tracker.finish(RunStatus.DONE)
    except AnotherRunActive as error:
        raise SystemExit(str(error)) from error


def select_work(args: argparse.Namespace, settings: Settings, session: Session) -> Selection:
    if args.lesson:
        lesson_ids, rejected = check_explicit(session, args.lesson)
        for lesson_id, why in rejected:
            print(f"skipping lesson {lesson_id}: {why}")
    else:
        series = args.series or (list(session.scalars(select(Series.slug))) if args.all else settings.audio.series)
        report = run_eligibility(session, settings.audio, series)
        print_report(report)
        lesson_ids = report.eligible
    jobs = jobs_for(session, lesson_ids, Order(args.order))
    work = work_for(session, jobs, settings.audio.transcriptions, retry_failed=args.retry_failed)
    counts: dict[str, SeriesCount] = {}
    for job in jobs:
        counts.setdefault(job.series_slug, SeriesCount()).lessons += 1
    for w in work:
        counts[w.job.series_slug].to_do += 1
    return Selection(work[: args.limit] if args.limit else work, counts)


def print_plan(selection: Selection) -> None:
    for slug, count in selection.series.items():
        print(f"  {slug}: {count.to_do} of {count.lessons} lessons to do")
    work = selection.work
    print(f"to do: {len(work)} lessons, {sum(w.job.duration_s for w in work) / 3600:.1f} h of audio")
    hours: dict[str, float] = {}
    for w in work:
        for step in step_names(w):
            hours[step] = hours.get(step, 0) + w.job.duration_s / 3600
    for step, total in hours.items():
        print(f"  {step}: {total:.1f} h")


def run_lessons(selection: Selection, settings: Settings, session: Session, tracker: RunTracker) -> None:
    # Imported here: it loads pyannote and torch, which nothing above needs.
    from data_pipelines.pipelines.audio.s05_transcribe import LessonProcessor

    git_sha, git_dirty = current_git_sha(), is_git_dirty()
    if git_dirty:
        print("note: the working tree has uncommitted changes; runs are recorded as dirty")
    work = selection.work
    tracker.plan(work)
    processor = LessonProcessor(
        session,
        settings.audio,
        work,
        hf_token=settings.hf_token.get_secret_value(),
        cache_root=settings.local_cache_dir,
        git_sha=git_sha,
        git_dirty=git_dirty,
        tracker=tracker,
    )
    consecutive = 0
    with make_progress(TextColumn("{task.fields[note]}")) as progress:
        bars = Bars(progress, tracker, selection.series)
        processor.on_step = bars.update
        for w in work:
            tracker.start_lesson(w)
            bars.start_lesson(w)
            try:
                note = processor.process(w)
            except Exception as error:  # noqa: BLE001 — recorded, and the run goes on
                consecutive += 1
                tracker.finish_lesson(ok=False, note=str(error) or repr(error))
            else:
                consecutive = 0
                tracker.finish_lesson(ok=True, note=note)
            bars.finish_lesson(tracker.state.recent[0])
            if consecutive >= MAX_CONSECUTIVE_FAILURES:
                raise RunAborted(f"{consecutive} lessons failed in a row, stopping")
    state = tracker.state
    took = (state.updated_at - state.started_at).total_seconds()
    print(f"{state.lessons_done} done, {state.lessons_failed} failed, in {format_duration(took)}")


if __name__ == "__main__":
    main()
