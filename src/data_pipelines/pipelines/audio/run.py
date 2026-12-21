"""Audio pipeline: eligibility, then the diarization pass, then (step 5) the
transcription pass, over a selection of lessons (m1-transcripts-plan.md §6).

    uv run python -m data_pipelines.pipelines.audio.run                       # everything eligible
    uv run python -m data_pipelines.pipelines.audio.run --manifest evaluation/qa/pilot.toml
    uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
    uv run python -m data_pipelines.pipelines.audio.run --lesson 13 --stage diarize

Resumable: what is done is what has rows, so rerunning picks up where an interrupted run
stopped. One run at a time (an advisory lock). Lessons named with --lesson or
--manifest may be outside [audio] series, but never held, unavailable or unstored.
"""

import argparse
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from data_pipelines.config import REPO_ROOT, get_settings
from data_pipelines.db import Stage
from data_pipelines.git_info import current_git_sha, is_git_dirty
from data_pipelines.pipelines.audio.manifest import load_manifest
from data_pipelines.pipelines.audio.s04_eligibility import print_report, run_eligibility
from data_pipelines.pipelines.audio.state import (
    AnotherRunActive,
    Order,
    audio_lock,
    check_explicit,
    jobs_for,
    needs_diarization,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--lesson", type=int, action="append", help="this lesson (repeatable)")
    which.add_argument("--manifest", type=Path, help="the lessons of a manifest (TOML)")
    which.add_argument("--series", help="the eligible lessons of one series")
    parser.add_argument("--limit", type=int, help="at most this many lessons per pass")
    parser.add_argument("--stage", choices=[s.value for s in Stage], help="only this pass")
    parser.add_argument("--retry-failed", action="store_true", help="also lessons whose last attempt failed")
    parser.add_argument("--force", action="store_true", help="a new row even where a current one exists")
    parser.add_argument("--order", choices=[o.value for o in Order], default=Order.NEWEST.value)
    parser.add_argument("--quiet", action="store_true", help="no line per lesson")
    args = parser.parse_args()

    if args.stage == Stage.TRANSCRIBE:
        raise SystemExit("the transcription pass isn't built yet (M1 step 5)")

    settings = get_settings()
    engine = create_engine(settings.database_url())
    try:
        with audio_lock(engine), Session(engine, expire_on_commit=False) as session:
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
                )
                if summary.aborted:
                    raise SystemExit("diarize pass aborted after repeated failures")
    except AnotherRunActive as error:
        raise SystemExit(str(error)) from error


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() or path.exists() else REPO_ROOT / path


if __name__ == "__main__":
    main()
