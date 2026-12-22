"""Audio pipeline: eligibility, diarization, then transcription and post-processing in
turn until nothing needs more effort, over a selection of lessons
(m1-transcripts-plan.md §5.6, §6).

    uv run python -m data_pipelines.pipelines.audio.run                       # everything eligible
    uv run python -m data_pipelines.pipelines.audio.run --manifest evaluation/qa/pilot.toml
    uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
    uv run python -m data_pipelines.pipelines.audio.run --lesson 13 --stage diarize
    uv run python -m data_pipelines.pipelines.audio.run --stage postprocess --force   # after a rule changed
    uv run python -m data_pipelines.pipelines.audio.run --manifest ... --config large_v3_greedy --no-activate

Resumable: what is done is what has rows, so rerunning picks up where an interrupted run
stopped. One run at a time (an advisory lock). Lessons named with --lesson or
--manifest may be outside [audio] series, but never held, unavailable or unstored.
"""

import argparse
import gc
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from data_pipelines.config import REPO_ROOT, AudioSettings, Settings, get_settings
from data_pipelines.db import Stage
from data_pipelines.git_info import current_git_sha, is_git_dirty
from data_pipelines.pipelines.audio.manifest import load_manifest
from data_pipelines.pipelines.audio.passes import PassAborted
from data_pipelines.pipelines.audio.progress import RunStatus, RunTracker
from data_pipelines.pipelines.audio.s04_eligibility import print_report, run_eligibility
from data_pipelines.pipelines.audio.state import (
    AnotherRunActive,
    LessonJob,
    Order,
    audio_lock,
    check_explicit,
    jobs_for,
    needs_diarization,
)
from data_pipelines.pipelines.audio.transcription_state import (
    needs_postprocessing,
    needs_transcription,
    requested_sections,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--lesson", type=int, action="append", help="this lesson (repeatable)")
    which.add_argument("--manifest", type=Path, help="the lessons of a manifest (TOML)")
    which.add_argument("--series", help="the eligible lessons of one series")
    parser.add_argument("--limit", type=int, help="at most this many lessons per pass")
    parser.add_argument("--stage", choices=[s.value for s in Stage], help="only this pass")
    parser.add_argument(
        "--effort", type=int, help="with --stage transcribe: 1, whole lessons (default), or the sections asked for at 2, 3, …"
    )
    parser.add_argument("--retry-failed", action="store_true", help="also lessons whose last attempt failed")
    parser.add_argument("--force", action="store_true", help="a new row even where a current one exists")
    parser.add_argument("--order", choices=[o.value for o in Order], default=Order.NEWEST.value)
    parser.add_argument(
        "--config", help="configuration for whole lessons, from [audio.transcription_configs] (default: the first of transcription_efforts)"
    )
    parser.add_argument(
        "--no-activate", action="store_true", help="store transcripts inactive (comparing configurations)"
    )
    parser.add_argument("--quiet", action="store_true", help="no line per lesson")
    args = parser.parse_args()

    settings = get_settings()
    config_name = args.config or settings.audio.transcription_efforts[0]
    if config_name not in settings.audio.transcription_configs:
        raise SystemExit(f"no transcription configuration {config_name!r} in config.toml")
    efforts = settings.audio.efforts_for(config_name)
    if args.effort is not None and args.stage != Stage.TRANSCRIBE:
        parser.error("--effort goes with --stage transcribe")
    if args.effort is not None and not 1 <= args.effort <= len(efforts):
        parser.error(f"--effort: {config_name} has efforts 1 to {len(efforts)}")
    engine = create_engine(settings.database_url())
    try:
        with audio_lock(engine), Session(engine, expire_on_commit=False) as session:
            # Written only once the lock is held: a second run, refused, must not
            # overwrite the first one's state.
            tracker = RunTracker(" ".join(sys.argv[1:]) or "everything eligible")
            try:
                _run(args, settings, efforts, session, tracker)
            except PassAborted as error:
                tracker.finish(RunStatus.ABORTED, str(error))
                raise SystemExit(str(error)) from error
            except BaseException as error:
                tracker.finish(RunStatus.STOPPED, repr(error))
                raise
            tracker.finish(RunStatus.DONE)
    except AnotherRunActive as error:
        raise SystemExit(str(error)) from error


def _run(args: argparse.Namespace, settings: Settings, efforts: list[str], session: Session, tracker: RunTracker) -> None:
    report = run_eligibility(session, settings.audio)
    print_report(report)

    if args.lesson or args.manifest:
        named = args.lesson or load_manifest(_resolve(args.manifest)).lesson_ids
        lesson_ids, rejected = check_explicit(session, named)
        for lesson_id, why in rejected:
            print(f"skipping lesson {lesson_id}: {why}")
    else:
        lesson_ids = report.eligible
    jobs = jobs_for(session, lesson_ids, Order(args.order))
    if args.series:
        jobs = [job for job in jobs if job.series_slug == args.series]
        if not jobs:
            print(f"no eligible lessons in {args.series!r}")

    git_sha, git_dirty = current_git_sha(), is_git_dirty()
    if git_dirty:
        print("note: the working tree has uncommitted changes; runs are recorded as dirty")

    if args.stage in (None, Stage.DIARIZE):
        # Imported here: it loads pyannote and torch, which nothing above needs.
        from data_pipelines.pipelines.audio.s05_diarize import diarize_pass

        todo = needs_diarization(session, jobs, retry_failed=args.retry_failed, force=args.force)
        print(f"diarize: {len(todo)} of {len(jobs)} selected lessons need it")
        summary = diarize_pass(
            session,
            todo[: args.limit] if args.limit else todo,
            settings.audio,
            hf_token=settings.hf_token.get_secret_value(),
            cache_root=settings.local_cache_dir,
            git_sha=git_sha,
            git_dirty=git_dirty,
            quiet=args.quiet,
            tracker=tracker,
        )
        if summary.aborted:
            raise PassAborted("diarize pass aborted after repeated failures")
        del summary
        _free_gpu()

    if args.stage != Stage.DIARIZE:
        _transcribe_and_postprocess(args, settings, efforts, session, tracker, jobs, git_sha, git_dirty)


def _transcribe_and_postprocess(
    args: argparse.Namespace,
    settings: Settings,
    efforts: list[str],
    session: Session,
    tracker: RunTracker,
    jobs: list[LessonJob],
    git_sha: str,
    git_dirty: bool,
) -> None:
    # Imported here: they load torch.
    from data_pipelines.pipelines.audio.s06_postprocess import postprocess_pass
    from data_pipelines.pipelines.audio.s06_transcribe import Transcribers, transcribe_pass

    audio: AudioSettings = settings.audio
    activate = not args.no_activate
    transcribers = Transcribers(audio)

    def transcribe(effort: int, *, retry_failed: bool) -> bool:
        """One pass at one effort. Whether there was anything to do."""
        name = efforts[effort - 1]
        if effort == 1:
            work = needs_transcription(session, jobs, name, retry_failed=retry_failed, force=args.force)
            print(f"transcribe[{name}]: {len(work)} of {len(jobs)} selected lessons need it")
            work = work[: args.limit] if args.limit else work
        else:
            work = requested_sections(session, jobs, efforts, effort, retry_failed=retry_failed)
        summary = transcribe_pass(
            session,
            work,
            audio,
            transcribers,
            config_name=name,
            effort=effort,
            cache_root=settings.local_cache_dir,
            git_sha=git_sha,
            git_dirty=git_dirty,
            quiet=args.quiet,
            tracker=tracker,
        )
        if summary.aborted:
            raise PassAborted("transcribe pass aborted after repeated failures")
        return bool(work)

    def postprocess(*, retry_failed: bool, force: bool) -> None:
        summary = postprocess_pass(
            session,
            needs_postprocessing(session, jobs, efforts, activate=activate, retry_failed=retry_failed, force=force),
            audio,
            config_name=efforts[0],
            activate=activate,
            git_sha=git_sha,
            git_dirty=git_dirty,
            quiet=args.quiet,
            tracker=tracker,
        )
        if summary.aborted:
            raise PassAborted("postprocess pass aborted after repeated failures")

    if args.stage == Stage.TRANSCRIBE:
        transcribe(args.effort or 1, retry_failed=args.retry_failed)
    elif args.stage == Stage.POSTPROCESS:
        postprocess(retry_failed=args.retry_failed, force=args.force)
    else:
        transcribe(1, retry_failed=args.retry_failed)
        # Each round answers every open request or records its failure, and a section can
        # only ask for a higher effort than it had, so this ends.
        retry_failed = args.retry_failed
        asked = True
        while asked:
            postprocess(retry_failed=retry_failed, force=False)
            # A list, not a generator: every effort gets its pass.
            asked = any([transcribe(effort, retry_failed=retry_failed) for effort in range(2, len(efforts) + 1)])
            retry_failed = False


def _free_gpu() -> None:
    """Let the diarization model go before the transcription model loads."""
    import torch

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() or path.exists() else REPO_ROOT / path


if __name__ == "__main__":
    main()
