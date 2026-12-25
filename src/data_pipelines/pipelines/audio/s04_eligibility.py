"""Stage 4: which lessons the audio stages may process (documents/pipelines/audio.md).

Selected: lessons of the chosen series (by default `[audio] series`) with stored audio and no
`lesson_unavailability` row. Of those, lessons with an open hold are not eligible.
Deterministic and fast; run at the start of every audio run, and runnable alone:

    uv run python -m data_pipelines.pipelines.audio.s04_eligibility

Automatic holds:

- `shared_audio`: another lesson, anywhere in the catalogue, has the same stored file.
  Both are held: which broadcast owns the file is a person's decision.
- `shared_url`: another available lesson has the same canonical source URL
  (processing/urls.py). Unavailable lessons are left out, because a lesson superseded
  by a reused URL shares it with its successor by definition.
- `short`: stored or decoded (active diarization) length under the series' minimum.

A hold is created only if the lesson has never had one for that reason: a hold a person
resolved stays resolved. Eligibility never resolves a hold itself. An open automatic
hold whose cause has gone is reported as stale, for a person to resolve.
"""

import argparse
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import create_engine, exists, select
from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings, get_settings
from data_pipelines.db import (
    AudioFile,
    Diarization,
    HoldReason,
    HoldSource,
    Lesson,
    LessonHold,
    LessonUnavailability,
    Series,
    StageRun,
)
from data_pipelines.pipelines.discover.text import pluralize
from data_pipelines.processing.urls import canonical_source_url

AUTOMATIC_REASONS = (HoldReason.SHARED_AUDIO, HoldReason.SHARED_URL, HoldReason.SHORT)
CREATED_BY = "eligibility"


@dataclass(frozen=True)
class WantedHold:
    lesson_id: int
    reason: HoldReason
    note: str


@dataclass
class EligibilityReport:
    unknown_series: list[str] = field(default_factory=list)
    # In the series, with audio, available.
    selected: list[int] = field(default_factory=list)
    # Selected, with no open hold.
    eligible: list[int] = field(default_factory=list)
    open_holds: Counter[HoldReason] = field(default_factory=Counter)
    created: list[WantedHold] = field(default_factory=list)
    # Open automatic holds whose cause is gone: (lesson id, reason).
    stale: list[tuple[int, HoldReason]] = field(default_factory=list)
    # In the series and available, but nothing stored.
    missing_audio: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class _Stored:
    lesson_id: int
    series_slug: str
    url: str
    content_hash: str
    duration_s: float
    available: bool


def run_eligibility(session: Session, audio: AudioSettings, series: Sequence[str] | None = None) -> EligibilityReport:
    """`series`: slugs; None for `[audio] series`. The caller commits the new holds, or
    rolls them back if it only wanted to know."""
    series = audio.series if series is None else series
    report = EligibilityReport()
    known = set(session.scalars(select(Series.slug).where(Series.slug.in_(series))))
    report.unknown_series = [slug for slug in series if slug not in known]

    stored = _stored_lessons(session)
    in_series = {s.lesson_id: s for s in stored if s.series_slug in series and s.available}
    report.selected = sorted(in_series)
    report.missing_audio = _missing_audio(session, series)

    wanted = [
        w
        for w in [
            *_shared_audio(stored),
            *_shared_url(stored),
            *_short(session, list(in_series.values()), audio),
        ]
        if w.lesson_id in in_series
    ]
    wanted_keys = {(w.lesson_id, w.reason) for w in wanted}

    holds = session.scalars(select(LessonHold).where(LessonHold.lesson_id.in_(report.selected))).all()
    ever = {(h.lesson_id, h.reason) for h in holds}
    for hold in wanted:
        if (hold.lesson_id, hold.reason) in ever:
            continue
        session.add(
            LessonHold(
                lesson_id=hold.lesson_id,
                reason=hold.reason,
                note=hold.note,
                source=HoldSource.AUTO,
                created_by=CREATED_BY,
            )
        )
        ever.add((hold.lesson_id, hold.reason))
        report.created.append(hold)
    session.flush()

    open_holds = session.scalars(
        select(LessonHold).where(LessonHold.lesson_id.in_(report.selected), LessonHold.resolved_at.is_(None))
    ).all()
    held = {h.lesson_id for h in open_holds}
    report.open_holds = Counter(h.reason for h in open_holds)
    report.stale = sorted(
        (h.lesson_id, h.reason)
        for h in open_holds
        if h.source == HoldSource.AUTO and (h.lesson_id, h.reason) not in wanted_keys
    )
    report.eligible = [lesson_id for lesson_id in report.selected if lesson_id not in held]
    return report


def _stored_lessons(session: Session) -> list[_Stored]:
    """Every lesson with stored audio, in the whole catalogue: a shared file or URL is
    suspicious whichever series the other lesson is in."""
    unavailable = exists().where(LessonUnavailability.lesson_id == Lesson.id)
    rows = session.execute(
        select(Lesson.id, Series.slug, Lesson.url, AudioFile.content_hash, AudioFile.duration_s, ~unavailable)
        .join(Series, Series.id == Lesson.series_id)
        .join(AudioFile, AudioFile.lesson_id == Lesson.id)
    ).all()
    return [_Stored(*row) for row in rows]


def _missing_audio(session: Session, series: Sequence[str]) -> list[int]:
    return sorted(
        session.scalars(
            select(Lesson.id)
            .join(Series, Series.id == Lesson.series_id)
            .where(
                Series.slug.in_(series),
                ~exists().where(AudioFile.lesson_id == Lesson.id),
                ~exists().where(LessonUnavailability.lesson_id == Lesson.id),
            )
        )
    )


def _shared(groups: dict[str, list[_Stored]], reason: HoldReason, what: str) -> list[WantedHold]:
    wanted = []
    for group in groups.values():
        if len(group) < 2:
            continue
        for lesson in group:
            others = ", ".join(f"{o.lesson_id} ({o.series_slug})" for o in group if o is not lesson)
            wanted.append(WantedHold(lesson.lesson_id, reason, f"{what} as {others}"))
    return wanted


def _shared_audio(stored: list[_Stored]) -> list[WantedHold]:
    groups: dict[str, list[_Stored]] = defaultdict(list)
    for lesson in stored:
        groups[lesson.content_hash].append(lesson)
    return _shared(groups, HoldReason.SHARED_AUDIO, "same stored file")


def _shared_url(stored: list[_Stored]) -> list[WantedHold]:
    groups: dict[str, list[_Stored]] = defaultdict(list)
    for lesson in stored:
        if lesson.available:
            groups[canonical_source_url(lesson.url)].append(lesson)
    return _shared(groups, HoldReason.SHARED_URL, "same source URL")


def _short(session: Session, lessons: list[_Stored], audio: AudioSettings) -> list[WantedHold]:
    """The stored length, and the decoded one where an active diarization measured it."""
    decoded_ms = {
        lesson_id: duration_ms
        for lesson_id, duration_ms in session.execute(
            select(Diarization.lesson_id, StageRun.audio_duration_ms)
            .join(StageRun, StageRun.id == Diarization.stage_run_id)
            .where(Diarization.is_active)
        )
        if duration_ms is not None
    }
    wanted = []
    for lesson in lessons:
        minimum = audio.min_duration_for(lesson.series_slug)
        lengths = [lesson.duration_s]
        if lesson.lesson_id in decoded_ms:
            lengths.append(decoded_ms[lesson.lesson_id] / 1000)
        shortest = min(lengths)
        if shortest < minimum:
            wanted.append(
                WantedHold(lesson.lesson_id, HoldReason.SHORT, f"{shortest:.0f} s, under the {minimum:.0f} s minimum")
            )
    return wanted


def print_report(report: EligibilityReport) -> None:
    for slug in report.unknown_series:
        print(f"WARNING: series {slug!r} is not in the catalogue")
    print(
        f"eligibility: {pluralize(len(report.selected), 'lesson')} selected, "
        f"{len(report.eligible)} eligible, {len(report.selected) - len(report.eligible)} held"
    )
    if report.open_holds:
        print("  open holds: " + ", ".join(f"{reason.value} {n}" for reason, n in sorted(report.open_holds.items())))
    for hold in report.created:
        print(f"  new hold: {hold.lesson_id} {hold.reason.value}: {hold.note}")
    for lesson_id, reason in report.stale:
        print(f"  stale hold (cause gone, resolve it if so): {lesson_id} {reason.value}")
    if report.missing_audio:
        print(f"  no stored audio: {', '.join(map(str, report.missing_audio))}")


def main() -> None:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    settings = get_settings()
    with Session(create_engine(settings.database_url())) as session:
        print_report(run_eligibility(session, settings.audio))
        session.commit()


if __name__ == "__main__":
    main()
