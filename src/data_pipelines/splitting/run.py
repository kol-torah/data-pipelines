"""Dividing lessons into questions, from the command line.

    uv run python -m data_pipelines.splitting.run texts 2210 4795
    uv run python -m data_pipelines.splitting.run split --setting qwen4 2210 4795
    uv run python -m data_pipelines.splitting.run check-reference 2210
    uv run python -m data_pipelines.splitting.run scores
    uv run python -m data_pipelines.splitting.run pair qwen4_q8 gemma4_31b_q8

`texts` builds and prints where each combined text is; `split` runs a model of
[splitting.settings]; `check-reference` says what is wrong or missing in one of Claude's
references; `scores` compares every run with them;
`pair` lists where two settings disagree, and what both got wrong.
"""

import argparse
import sys
from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.splitting.checks import check
from data_pipelines.splitting.items import LineRange, Reply, covered, problems
from data_pipelines.splitting.lesson_text import lesson_text
from data_pipelines.splitting.pair import places, shared_mistakes
from data_pipelines.splitting.programs import load_programs
from data_pipelines.splitting.score import Score, score
from data_pipelines.splitting.split import split_lesson
from data_pipelines.splitting.store import Store
from data_pipelines.splitting.text import Line


def texts(db: Session, store: Store, lesson_ids: list[int]) -> None:
    for lesson_id in lesson_ids:
        text, _ = lesson_text(db, lesson_id, get_settings().splitting)
        path = store.save_text(text)
        differing = sum(line.other is not None for line in text.lines)
        added = sum(line.from_second for line in text.lines)
        print(f"{lesson_id}: {len(text.lines)} lines, {differing} differ, {added} only in the second · {path}")


def split(db: Session, store: Store, setting_name: str, lesson_ids: list[int]) -> None:
    settings = get_settings()
    setting = settings.splitting.settings.get(setting_name)
    if setting is None:
        sys.exit(f"no setting {setting_name!r}; there are: {', '.join(settings.splitting.settings)}")
    if setting.api_base is None and settings.openai_api_key is None:
        sys.exit("a hosted model needs OPENAI_API_KEY in .env")
    # A server on this machine wants a key but doesn't look at it.
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key and setting.api_base is None else "local"
    for lesson_id in lesson_ids:
        text, transcripts = lesson_text(db, lesson_id, settings.splitting)
        store.save_text(text)
        print(f"{lesson_id}, {setting_name}:")
        run = split_lesson(text, load_programs()[text.series_slug], setting_name, setting, key, transcripts)
        attempts = [a for w in run.windows for a in w.attempts]
        print(
            f"  {len(run.items)} items, {sum(i.kind == 'question' for i in run.items)} questions, "
            f"{sum(a.elapsed_s for a in attempts):.0f} s of model time, ${sum(a.cost_usd for a in attempts):.4f} · "
            f"{store.save_run(run)}"
        )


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
    run.add_argument("lessons", type=int, nargs="+")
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
        else:
            split(db, store, args.setting, args.lessons)


if __name__ == "__main__":
    main()
