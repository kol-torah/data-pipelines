"""Testing utility: delete every lesson for one series — and its dependent
audio_files / lesson_downloads / lesson_duplicates / lesson_unavailability / lesson_holds /
stage_runs rows — so s01_discover + s02_download can be re-run against it from scratch.

Refused if any of the series' lessons has a diarization or a transcript
(m1-transcripts-plan.md §3), unless --force is given, which deletes those too. They cost
GPU-hours, so losing them takes asking twice.

Deliberately does NOT touch the S3 bucket. That's the point: after this runs,
s01_discover finds nothing in the database and re-inserts every lesson as "new", and
s02_download's recover_from_bucket (storage.py) finds the audio already uploaded from
the previous run and reconstructs the audio_files row from bucket metadata instead of
re-downloading — this is the only way to exercise that path without waiting for a real
database reset.

Run with: uv run python -m data_pipelines.pipelines.discover.reset_series <series-slug>
"""

import argparse

from sqlalchemy import create_engine, delete, exists, or_, select
from sqlalchemy.orm import Session

from data_pipelines.config import get_settings
from data_pipelines.db import (
    AudioFile,
    Diarization,
    EffortRequest,
    Lesson,
    LessonDownload,
    LessonDuplicate,
    LessonHold,
    LessonSpeaker,
    LessonUnavailability,
    Series,
    StageRun,
    Transcript,
    Transcription,
    TranscriptReference,
)
from data_pipelines.pipelines.discover.text import pluralize


class LessonsHaveArtifacts(Exception):
    """The series has lessons with diarizations or transcripts, and reset wasn't forced."""


def lessons_with_artifacts(session: Session, series_id: int) -> int:
    """How many of the series' lessons have a diarization, a transcript, or passages
    someone corrected."""
    has_artifact = or_(
        exists().where(Diarization.lesson_id == Lesson.id),
        exists().where(Transcription.lesson_id == Lesson.id),
        exists().where(Transcript.lesson_id == Lesson.id),
        exists().where(TranscriptReference.lesson_id == Lesson.id),
    )
    return len(list(session.scalars(select(Lesson.id).where(Lesson.series_id == series_id, has_artifact))))


def delete_series_lessons(session: Session, series: Series, *, force: bool = False) -> int:
    """None of lessons' child tables have an ON DELETE CASCADE (see the alembic
    migrations) — children have to be deleted before the lessons rows they
    reference. Returns the number of lesson rows deleted.

    If any lesson has a diarization or a transcript, raises LessonsHaveArtifacts and
    deletes nothing, unless `force`, which deletes them as well. Holds and stage runs are
    always deleted with their lessons: the lessons come back with new ids, which no hold
    would follow."""
    blocked = lessons_with_artifacts(session, series.id)
    if blocked and not force:
        raise LessonsHaveArtifacts(
            f"{series.slug}: {pluralize(blocked, 'lesson')} already diarized or transcribed; "
            f"not deleting without force"
        )
    lesson_ids = list(session.scalars(select(Lesson.id).where(Lesson.series_id == series.id)))
    # Transcripts reference transcriptions, both reference diarizations, and all of them
    # and the requests reference stage runs. A transcription may reference another, which
    # one statement deletes together.
    session.execute(delete(Transcript).where(Transcript.lesson_id.in_(lesson_ids)))
    session.execute(delete(Transcription).where(Transcription.lesson_id.in_(lesson_ids)))
    session.execute(delete(TranscriptReference).where(TranscriptReference.lesson_id.in_(lesson_ids)))
    session.execute(delete(EffortRequest).where(EffortRequest.lesson_id.in_(lesson_ids)))
    session.execute(delete(Diarization).where(Diarization.lesson_id.in_(lesson_ids)))
    session.execute(
        delete(LessonDuplicate).where(
            LessonDuplicate.lesson_id.in_(lesson_ids) | LessonDuplicate.duplicate_of_id.in_(lesson_ids)
        )
    )
    session.execute(
        delete(LessonUnavailability).where(
            LessonUnavailability.lesson_id.in_(lesson_ids)
            | LessonUnavailability.superseded_by_id.in_(lesson_ids)
        )
    )
    session.execute(delete(LessonSpeaker).where(LessonSpeaker.lesson_id.in_(lesson_ids)))
    session.execute(delete(LessonHold).where(LessonHold.lesson_id.in_(lesson_ids)))
    session.execute(delete(StageRun).where(StageRun.lesson_id.in_(lesson_ids)))
    session.execute(delete(AudioFile).where(AudioFile.lesson_id.in_(lesson_ids)))
    session.execute(delete(LessonDownload).where(LessonDownload.lesson_id.in_(lesson_ids)))
    session.execute(delete(Lesson).where(Lesson.id.in_(lesson_ids)))
    session.commit()
    return len(lesson_ids)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    # Required, unlike the discover-stage CLIs' optional slug (which defaults to
    # "every series") — this is destructive, so an unqualified run must not be able
    # to wipe every series' lessons at once.
    parser.add_argument("series_slug")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument(
        "--force",
        action="store_true",
        help="also delete diarizations and transcripts, instead of refusing when there are any",
    )
    args = parser.parse_args()

    engine = create_engine(get_settings().database_url())
    with Session(engine) as session:
        series = session.scalar(select(Series).where(Series.slug == args.series_slug))
        if series is None:
            raise SystemExit(f"no series with slug {args.series_slug!r}")

        lesson_count = len(series.lessons)
        if lesson_count == 0:
            print(f"{series.slug}: no lessons to delete")
            return
        blocked = lessons_with_artifacts(session, series.id)
        if blocked and not args.force:
            raise SystemExit(
                f"{series.slug}: {pluralize(blocked, 'lesson')} already diarized or transcribed; "
                f"pass --force to delete their diarizations and transcripts too"
            )
        losing = (
            f" THIS ALSO DELETES the diarizations and transcripts of {pluralize(blocked, 'lesson')}."
            if blocked
            else ""
        )

        if not args.yes:
            answer = input(
                f"Delete {pluralize(lesson_count, 'lesson')} for {series.slug!r} "
                f"(and their audio_files/lesson_downloads/lesson_duplicates/lesson_unavailability/"
                f"lesson_holds/stage_runs rows)? "
                f"The S3 bucket is not touched.{losing} [y/N] "
            )
            if answer.strip().lower() != "y":
                print("aborted")
                return

        deleted = delete_series_lessons(session, series, force=args.force)
        print(f"{series.slug}: deleted {pluralize(deleted, 'lesson')}")


if __name__ == "__main__":
    main()
