"""Manual holds (documents/pipelines/audio.md).

    uv run python -m data_pipelines.pipelines.audio.holds add 4623 --reason wrong_recording --note "file dated 22.12.23"
    uv run python -m data_pipelines.pipelines.audio.holds resolve 4626 --note "listened, correct broadcast"
    uv run python -m data_pipelines.pipelines.audio.holds list [--open] [--series SLUG] [--lesson ID]

`resolve` resolves every open hold of the lesson, or only the one given with --reason.
A resolved hold is kept, so eligibility won't recreate it.
"""

import argparse
import getpass
from dataclasses import dataclass
from datetime import UTC, datetime

from rich.console import Console
from rich.table import Table
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.db import HoldReason, HoldSource, Lesson, LessonHold, Series


class HoldError(Exception):
    pass


def add_hold(session: Session, lesson_id: int, reason: HoldReason, note: str | None, by: str) -> LessonHold:
    if session.get(Lesson, lesson_id) is None:
        raise HoldError(f"no lesson {lesson_id}")
    if _open(session, lesson_id, reason):
        raise HoldError(f"lesson {lesson_id} already has an open {reason.value} hold")
    hold = LessonHold(lesson_id=lesson_id, reason=reason, note=note, source=HoldSource.MANUAL, created_by=by)
    session.add(hold)
    session.commit()
    return hold


def resolve_holds(
    session: Session, lesson_id: int, note: str, reason: HoldReason | None = None
) -> list[LessonHold]:
    holds = _open(session, lesson_id, reason)
    if not holds:
        which = f" {reason.value}" if reason else ""
        raise HoldError(f"lesson {lesson_id} has no open{which} hold")
    now = datetime.now(UTC)
    for hold in holds:
        hold.resolved_at = now
        hold.resolved_note = note
    session.commit()
    return holds


@dataclass(frozen=True)
class HoldRow:
    hold: LessonHold
    series_slug: str


def list_holds(
    session: Session, *, open_only: bool = False, series_slug: str | None = None, lesson_id: int | None = None
) -> list[HoldRow]:
    query = (
        select(LessonHold, Series.slug)
        .join(Lesson, Lesson.id == LessonHold.lesson_id)
        .join(Series, Series.id == Lesson.series_id)
        .order_by(LessonHold.lesson_id, LessonHold.created_at)
    )
    if open_only:
        query = query.where(LessonHold.resolved_at.is_(None))
    if series_slug:
        query = query.where(Series.slug == series_slug)
    if lesson_id is not None:
        query = query.where(LessonHold.lesson_id == lesson_id)
    return [HoldRow(hold, slug) for hold, slug in session.execute(query)]


def _open(session: Session, lesson_id: int, reason: HoldReason | None) -> list[LessonHold]:
    query = select(LessonHold).where(LessonHold.lesson_id == lesson_id, LessonHold.resolved_at.is_(None))
    if reason is not None:
        query = query.where(LessonHold.reason == reason)
    return list(session.scalars(query))


def _print(rows: list[HoldRow]) -> None:
    table = Table()
    for column in ("lesson", "series", "reason", "source", "created", "resolved", "note"):
        table.add_column(column)
    for row in rows:
        hold = row.hold
        resolved = f"{hold.resolved_at:%Y-%m-%d}: {hold.resolved_note or ''}" if hold.resolved_at else ""
        table.add_row(
            str(hold.lesson_id),
            row.series_slug,
            hold.reason.value,
            f"{hold.source.value} ({hold.created_by})",
            f"{hold.created_at:%Y-%m-%d}",
            resolved,
            hold.note or "",
        )
    Console().print(table)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    reasons = [r.value for r in HoldReason]

    add = commands.add_parser("add", help="hold a lesson")
    add.add_argument("lesson_id", type=int)
    add.add_argument("--reason", required=True, choices=reasons)
    add.add_argument("--note")
    add.add_argument("--by", default=getpass.getuser(), help="who is holding it (default: you)")

    resolve = commands.add_parser("resolve", help="resolve a lesson's open holds")
    resolve.add_argument("lesson_id", type=int)
    resolve.add_argument("--note", required=True)
    resolve.add_argument("--reason", choices=reasons, help="only this hold")

    show = commands.add_parser("list", help="list holds")
    show.add_argument("--open", action="store_true", help="only open holds")
    show.add_argument("--series")
    show.add_argument("--lesson", type=int)

    args = parser.parse_args()
    with Session(create_engine(get_settings().database_url())) as session:
        try:
            if args.command == "add":
                hold = add_hold(session, args.lesson_id, HoldReason(args.reason), args.note, args.by)
                print(f"held {hold.lesson_id}: {hold.reason.value}")
            elif args.command == "resolve":
                reason = HoldReason(args.reason) if args.reason else None
                for hold in resolve_holds(session, args.lesson_id, args.note, reason):
                    print(f"resolved {hold.lesson_id}: {hold.reason.value}")
            else:
                _print(list_holds(session, open_only=args.open, series_slug=args.series, lesson_id=args.lesson))
        except HoldError as error:
            raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
