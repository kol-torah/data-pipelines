"""Dividing lessons into questions, from the command line.

    uv run python -m data_pipelines.splitting.run texts 2210 4795
    uv run python -m data_pipelines.splitting.run split --setting qwen4_q8 2210 4795
    uv run python -m data_pipelines.splitting.run split --setting qwen4_q8 --series r-butbul-sichat-hulin
    uv run python -m data_pipelines.splitting.run check-reference 2210
    uv run python -m data_pipelines.splitting.run scores
    uv run python -m data_pipelines.splitting.run pair qwen4_q8 luna_high

`texts` builds and prints where each combined text is; `split` runs a model of
[splitting.settings], and with --series (repeatable) divides every transcribed lesson of the
series that it hasn't divided yet, newest first; `check-reference` says what is wrong or missing in one of Claude's
references; `scores` compares every run with them;
`pair` lists where two settings disagree, and what both got wrong.
"""

import argparse
import os
import signal
import sys
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import create_engine, exists, select
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.db import Lesson, LessonHold, Series
from data_pipelines.pipelines.audio.state import Order, jobs_for, work_for
from data_pipelines.splitting.checks import check
from data_pipelines.splitting.items import LineRange, Reply, covered, problems
from data_pipelines.splitting.lesson_text import lesson_text
from data_pipelines.splitting.pair import places, shared_mistakes
from data_pipelines.splitting.programs import load_programs
from data_pipelines.splitting.prompt import instructions_id
from data_pipelines.splitting.score import Score, score
from data_pipelines.splitting.split import split_lesson
from data_pipelines.splitting.store import Store
from data_pipelines.splitting.text import LessonText, Line

# The server or the machine, not the lesson.
MAX_CONSECUTIVE_FAILURES = 5


def texts(db: Session, store: Store, lesson_ids: list[int]) -> None:
    for lesson_id in lesson_ids:
        text, _ = lesson_text(db, lesson_id, get_settings().splitting)
        path = store.save_text(text)
        differing = sum(line.other is not None for line in text.lines)
        added = sum(line.from_second for line in text.lines)
        print(f"{lesson_id}: {len(text.lines)} lines, {differing} differ, {added} only in the second · {path}")


def split(db: Session, store: Store, setting_name: str, lesson_ids: list[int], *, only_new: bool = False) -> None:
    """`only_new`: leave out lessons already divided, and go on when one fails."""
    settings = get_settings()
    setting = settings.splitting.settings.get(setting_name)
    if setting is None:
        sys.exit(f"no setting {setting_name!r}; there are: {', '.join(settings.splitting.settings)}")
    if setting.api_base is None and settings.openai_api_key is None:
        sys.exit("a hosted model needs OPENAI_API_KEY in .env")
    # A server on this machine wants a key but doesn't look at it.
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key and setting.api_base is None else "local"
    failures = 0
    for n, lesson_id in enumerate(lesson_ids, start=1):
        try:
            text, transcripts = lesson_text(db, lesson_id, settings.splitting)
            if only_new and is_divided(store, text, setting_name):
                continue
            store.save_text(text)
            print(f"{datetime.now():%a %H:%M} · {n}/{len(lesson_ids)} · {lesson_id}, {setting_name}:", flush=True)
            run = split_lesson(text, load_programs()[text.series_slug], setting_name, setting, key, transcripts)
        except Exception as error:  # noqa: BLE001 — one lesson shouldn't stop a night's work
            if not only_new:
                raise
            failures += 1
            print(f"  FAILED: {str(error)[:300]}", flush=True)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                sys.exit(f"{failures} lessons failed in a row, stopping")
            continue
        failures = 0
        attempts = [a for w in run.windows for a in w.attempts]
        print(
            f"  {len(run.items)} items, {sum(i.kind == 'question' for i in run.items)} questions, "
            f"{sum(a.elapsed_s for a in attempts):.0f} s of model time, ${sum(a.cost_usd for a in attempts):.4f} · "
            f"{store.save_run(run)}",
            flush=True,
        )


def is_divided(store: Store, text: LessonText, setting_name: str) -> bool:
    """This very text, with today's instructions."""
    return any(
        run.setting_name == setting_name and run.text_id == text.text_id and run.instructions == instructions_id()
        for run in store.runs(text.lesson_id)
    )


def transcribed(db: Session, slugs: Sequence[str]) -> list[int]:
    """The lessons of these series that both transcriptions are ready for, series by series
    as given, newest first. Lessons on hold are left out."""
    wanted = [name for name in (get_settings().splitting.main, get_settings().splitting.second) if name]
    ready: list[int] = []
    for slug in slugs:
        ids = db.scalars(
            select(Lesson.id)
            .join(Series, Series.id == Lesson.series_id)
            .where(
                Series.slug == slug,
                ~exists().where(LessonHold.lesson_id == Lesson.id, LessonHold.resolved_at.is_(None)),
            )
        )
        jobs = jobs_for(db, list(ids), Order.NEWEST)
        missing = {work.job.lesson_id for work in work_for(db, jobs, wanted, retry_failed=True)}
        ready += [job.lesson_id for job in jobs if job.lesson_id not in missing]
    return ready


def check_reference(store: Store, lesson_id: int) -> None:
    reference = store.reference(lesson_id)
    if reference is None:
        sys.exit(f"lesson {lesson_id} has no reference")
    text = store.text(reference.text_id)
    wrong = problems(Reply(items=reference.items), 1, len(text.lines))
    print("\n".join(wrong) if wrong else "every item can be used")
    found = check(text.lines, reference.items, load_programs()[text.series_slug])
    print("lines in no item:", ", ".join(f"{r.first}-{r.last}" for r in found.uncovered) or "none")
    print("callers announced with no question after:", found.callers_without_question or "none")


def scores(store: Store) -> None:
    by_setting: dict[str, list[Score]] = defaultdict(list)
    for lesson_id in store.lesson_ids():
        reference = store.reference(lesson_id)
        if reference is None:
            continue
        lines = store.text(reference.text_id).lines
        for run in store.runs(lesson_id):
            if run.text_id == reference.text_id:
                by_setting[f"{run.setting_name}, instructions {run.instructions or 'of 2026-12-24'}"].append(result := score(lines, reference.items, run.items))
                print(f"{lesson_id} {run.run_id}: {result}")
    for name, results in sorted(by_setting.items()):
        print(f"{name}, {len(results)} runs: {Score.total(results)}")


def pair(store: Store, first_name: str, second_name: str) -> None:
    """The newest run of each setting, lesson by lesson."""
    for lesson_id in store.lesson_ids():
        newest = {run.setting_name: run for run in store.runs(lesson_id)}
        if first_name not in newest or second_name not in newest:
            continue
        first, second = newest[first_name], newest[second_name]
        if first.text_id != second.text_id:
            print(f"{lesson_id}: the two read different texts")
            continue
        lines = store.text(first.text_id).lines
        found = places(lines, first.items, second.items)
        disputed = [p for p in found if p.differences]
        share = len(covered(r for p in disputed for r in p.lines)) / len(lines)
        print(f"{lesson_id}: {len(found)} places, {len(disputed)} disputed ({share:.0%} of the lines)")
        for p in disputed:
            titles = " | ".join(" + ".join(i.title for i in side) or "-" for side in (p.first, p.second))
            print(f"  {_at(lines, p.lines)} {', '.join(p.differences)}: {titles}")
        reference = store.reference(lesson_id)
        if reference is not None and reference.text_id == first.text_id:
            for m in shared_mistakes(lines, reference.items, found):
                print(f"  both wrong, {_at(lines, m.lines)} {m.what}")


def _at(lines: Sequence[Line], ranges: Sequence[LineRange]) -> str:
    seconds = lines[ranges[0].first - 1].start_ms // 1000
    return f"{seconds // 60}:{seconds % 60:02} (lines {', '.join(f'{r.first}-{r.last}' for r in ranges)})"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("texts")
    build.add_argument("lessons", type=int, nargs="+")
    run = commands.add_parser("split")
    run.add_argument("--setting", required=True)
    which = run.add_mutually_exclusive_group(required=True)
    which.add_argument("lessons", type=int, nargs="*", default=[])
    which.add_argument("--series", action="append", choices=sorted(load_programs()))
    commands.add_parser("check-reference").add_argument("lesson", type=int)
    commands.add_parser("scores")
    two = commands.add_parser("pair")
    two.add_argument("first")
    two.add_argument("second")
    args = parser.parse_args()
    store = Store.default()
    if args.command == "scores":
        scores(store)
        return
    if args.command == "pair":
        pair(store, args.first, args.second)
        return
    if args.command == "check-reference":
        check_reference(store, args.lesson)
        return
    with Session(create_engine(get_settings().database_url())) as db:
        if args.command == "texts":
            texts(db, store, args.lessons)
        elif args.series:
            # Otherwise Ctrl-C waits for every request already sent, which takes minutes.
            # Nothing is lost by it: a lesson is saved whole or not at all.
            signal.signal(signal.SIGINT, lambda *_: os._exit(130))
            lesson_ids = transcribed(db, args.series)
            print(f"{len(lesson_ids)} transcribed lessons in {', '.join(args.series)}")
            split(db, store, args.setting, lesson_ids, only_new=True)
        else:
            split(db, store, args.setting, args.lessons)


if __name__ == "__main__":
    main()
