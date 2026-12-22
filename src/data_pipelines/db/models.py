from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from data_pipelines.db.base import Base, TextEnum

# Defined with the transcript it describes, so processing code needn't import the
# database layer.
from data_pipelines.processing.transcript import CheckStatus


class Speaker(Base):
    """documents/database-schema.md §3.1. Was `rabbis` — renamed because the sources
    also carry doctors, professors, a הרבנית and lay teachers
    (catalogue-redesign-plan.md §1). `name_he`/`name_en` carry the honorific, which is
    what keeps "most of these are rabbis" visible despite the table's name."""

    __tablename__ = "speakers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name_he: Mapped[str]
    name_en: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    aliases: Mapped[list["SpeakerAlias"]] = relationship(back_populates="speaker")


class SpeakerAlias(Base):
    """documents/database-schema.md §3.2. One spelling → one speaker.

    The name itself is the primary key, not a surrogate: that is what guarantees a
    given spelling can never resolve to two speakers. Matching on the *whole* name is
    also what keeps the substring traps out (`אבוטבול` contains `בוטבול`,
    `לוינשטיין` contains `לוי`) — see documents/pipelines/kolel-channels.md §3.2."""

    __tablename__ = "speaker_aliases"

    name_he: Mapped[str] = mapped_column(primary_key=True)
    speaker_id: Mapped[int] = mapped_column(ForeignKey("speakers.id"), index=True)

    speaker: Mapped["Speaker"] = relationship(back_populates="aliases")


class LessonType(Base):
    """documents/database-schema.md §4.4. Replaces the free-string `lesson_type`.

    A side table rather than a PG enum: adding a value is a row, not a migration, and
    the admin UI can list them. The vocabulary is one axis — subject, not format —
    with `qa` the deliberate exception (catalogue-redesign-plan.md §3.3)."""

    __tablename__ = "lesson_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(unique=True)
    name_he: Mapped[str]
    name_en: Mapped[str]
    sort_order: Mapped[int] = mapped_column(default=0)


class Source(Base):
    """documents/database-schema.md §3.6. Somewhere we poll — one row per channel or
    site, not per series.

    Owns the download mechanics (`platform`) and the title parser (`parser_key`), and
    is the unit rate limiting and `prediscover` work against. A source feeds many
    series; a series may draw from several of a source's playlists."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    platform: Mapped[str]
    external_id: Mapped[str]
    parser_key: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    rules: Mapped[list["IngestRule"]] = relationship(back_populates="source")


class IngestRule(Base):
    """documents/database-schema.md §3.7. How one series gets filled from one source.

    Replaces `series.adapter_key` and the playlist ids that used to be class constants
    (§4.1's "expected to be refactored as more series are onboarded"): locations became
    data, parsing stayed code."""

    __tablename__ = "ingest_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    kind: Mapped[str]
    # Genuinely polymorphic per `kind` — a playlist id, a speaker list, or nothing —
    # so the shape can't be columns. Typing is supplied by a per-kind Pydantic model
    # validated when the rule is loaded, which is a stronger guarantee than a wide
    # table of mutually-exclusive nullable columns would give.
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Set when accepting the playlist *was* the attribution decision — a curated
    # series whose titles never name the speaker.
    default_speaker_id: Mapped[int | None] = mapped_column(ForeignKey("speakers.id"))
    priority: Mapped[int] = mapped_column(default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    source: Mapped["Source"] = relationship(back_populates="rules")
    series: Mapped["Series"] = relationship(back_populates="rules")
    default_speaker: Mapped["Speaker | None"] = relationship()


class Series(Base):
    """documents/database-schema.md §3.3.

    Deliberately has **no speaker**: a series is an editorial grouping, and who taught
    it is a fact about each lesson (`lesson_speakers`). "Which speakers are in this
    series" is the `series_speakers` view, never a column here."""

    __tablename__ = "series"

    id: Mapped[int] = mapped_column(primary_key=True)
    name_he: Mapped[str]
    name_en: Mapped[str]
    slug: Mapped[str] = mapped_column(unique=True)
    lesson_type_id: Mapped[int] = mapped_column(ForeignKey("lesson_types.id"))
    description_he: Mapped[str | None]
    description_en: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson_type: Mapped["LessonType"] = relationship()
    lessons: Mapped[list["Lesson"]] = relationship(back_populates="series")
    rules: Mapped[list["IngestRule"]] = relationship(back_populates="series")


class Lesson(Base):
    """documents/database-schema.md §3.4."""

    __tablename__ = "lessons"
    # Keyed on the *source*, not the series: one video is one lesson however many rules
    # claim it, so it downloads and transcribes once. Not hypothetical — InDyHd2bKCA was
    # stored twice under the old (series_id, external_id) key.
    __table_args__ = (UniqueConstraint("source_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    external_id: Mapped[str]
    url: Mapped[str]
    title_he: Mapped[str]
    title_en: Mapped[str | None]
    description_he: Mapped[str | None]
    description_en: Mapped[str | None]
    # The speaker string exactly as the title or description gave it, kept after
    # resolution so adding an alias later can re-resolve without re-scraping, and so
    # unresolved names have somewhere to be queued from.
    speaker_raw: Mapped[str | None]
    lesson_type_id: Mapped[int | None] = mapped_column(ForeignKey("lesson_types.id"))
    published_at: Mapped[datetime | None]
    recorded_at: Mapped[datetime | None]
    discovered_at: Mapped[datetime] = mapped_column(server_default=func.now())

    source: Mapped["Source"] = relationship()
    series: Mapped["Series"] = relationship(back_populates="lessons")
    lesson_type: Mapped["LessonType | None"] = relationship()
    speakers: Mapped[list["LessonSpeaker"]] = relationship(back_populates="lesson")
    audio_file: Mapped["AudioFile | None"] = relationship(back_populates="lesson")
    download: Mapped["LessonDownload | None"] = relationship(back_populates="lesson")


class LessonSpeaker(Base):
    """documents/database-schema.md §3.5. Who actually taught this lesson.

    Zero rows means nobody was identified; two means co-taught (Har Etzion's
    `הרב יעקב מדן והרב אמנון בזק`, 289 videos). Neither is expressible when the
    speaker hangs off the series."""

    __tablename__ = "lesson_speakers"

    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    speaker_id: Mapped[int] = mapped_column(ForeignKey("speakers.id"), primary_key=True)
    position: Mapped[int] = mapped_column(default=1)

    lesson: Mapped["Lesson"] = relationship(back_populates="speakers")
    speaker: Mapped["Speaker"] = relationship()


class SeriesSpeaker(Base):
    """**Read-only view**, not a table — documents/database-schema.md §4.6.

    "Who teaches this series" is derived from its lessons' speakers, so it is a view and
    can never drift. Mapped here only so callers can select it with the same typed
    machinery as everything else; nothing writes to it, and Alembic is told to leave it
    alone (`is_view`, see alembic/env.py).

    A series with no lessons yet simply has no rows here, which every caller has to
    tolerate — a series always starts empty."""

    __tablename__ = "series_speakers"
    __table_args__ = {"info": {"is_view": True}}

    series_id: Mapped[int] = mapped_column(primary_key=True)
    speaker_id: Mapped[int] = mapped_column(primary_key=True)
    lesson_count: Mapped[int]


class LessonDownload(Base):
    """documents/database-schema.md §3.4a."""

    __tablename__ = "lesson_downloads"

    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    local_path: Mapped[str]
    bytes: Mapped[int]
    downloaded_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship(back_populates="download")


class AudioFile(Base):
    """documents/database-schema.md §3.4."""

    __tablename__ = "audio_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), unique=True)
    content_hash: Mapped[str] = mapped_column(index=True)
    storage_key: Mapped[str] = mapped_column(unique=True)
    format: Mapped[str]
    duration_s: Mapped[float]
    bytes: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship(back_populates="audio_file")


class LessonDuplicate(Base):
    """documents/database-schema.md §3.5."""

    __tablename__ = "lesson_duplicates"

    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    duplicate_of_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"))
    method: Mapped[str]
    score: Mapped[float | None]
    decided_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship(foreign_keys=[lesson_id])
    duplicate_of: Mapped["Lesson"] = relationship(foreign_keys=[duplicate_of_id])


class UnavailabilityReason(StrEnum):
    """Why a lesson can no longer be pointed to at its source. The `reason` column's
    check constraint is built from this, so the two can't disagree."""

    # A newer lesson from the same source now claims this lesson's URL — the source
    # replaced the file in place (emess-radio-plan.md §2.2).
    SOURCE_URL_REUSED = "source_url_reused"


class LessonUnavailability(Base):
    """documents/database-schema.md §3.7. A row means the lesson's source no longer has
    it, so nothing public may point to it.

    Row presence rather than a status column on `lessons` (§4.5): the state is a fact
    discovered at one moment, with a reason, and removing it is deleting the row."""

    __tablename__ = "lesson_unavailability"
    __table_args__ = (
        CheckConstraint(
            "reason IN (" + ", ".join(f"'{r.value}'" for r in UnavailabilityReason) + ")",
            name="reason",
        ),
    )

    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), primary_key=True)
    reason: Mapped[UnavailabilityReason] = mapped_column(TextEnum(UnavailabilityReason))
    # For SOURCE_URL_REUSED, the lesson that now owns the URL.
    superseded_by_id: Mapped[int | None] = mapped_column(ForeignKey("lessons.id"))
    detected_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship(foreign_keys=[lesson_id])
    superseded_by: Mapped["Lesson | None"] = relationship(foreign_keys=[superseded_by_id])


def _in_enum(column: str, enum: type[StrEnum]) -> str:
    """The SQL of a check constraint that keeps a text column inside a StrEnum, so the
    two can't disagree. Migrations freeze the list they were written with."""
    return f"{column} IN (" + ", ".join(f"'{member.value}'" for member in enum) + ")"


# ============ Audio stages (m1-transcripts-plan.md §3) ============


class HoldReason(StrEnum):
    # Automatic (stage 4): two lessons share one file or one canonical URL, and which
    # broadcast owns it is a person's decision.
    SHARED_AUDIO = "shared_audio"
    SHARED_URL = "shared_url"
    # Automatic: shorter than [audio] min_duration_s.
    SHORT = "short"
    # Manual.
    WRONG_RECORDING = "wrong_recording"
    SUBSTITUTE_RABBI = "substitute_rabbi"
    NOT_QA = "not_qa"
    OTHER = "other"


class HoldSource(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class LessonHold(Base):
    """m1-transcripts-plan.md §3–§4. An open hold (resolved_at null) keeps a lesson out
    of the audio stages, and later out of everything public.

    A hold a person decides is fine is resolved, never deleted: eligibility looks at
    resolved holds too, so it doesn't recreate an automatic hold someone already
    cleared. At most one open hold per lesson and reason."""

    __tablename__ = "lesson_holds"
    __table_args__ = (
        CheckConstraint(_in_enum("reason", HoldReason), name="reason"),
        CheckConstraint(_in_enum("source", HoldSource), name="source"),
        Index(
            "uq_lesson_holds_open_lesson_reason",
            "lesson_id",
            "reason",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    reason: Mapped[HoldReason] = mapped_column(TextEnum(HoldReason))
    note: Mapped[str | None]
    source: Mapped[HoldSource] = mapped_column(TextEnum(HoldSource))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Who: "eligibility" for automatic holds, a person's name for manual ones.
    created_by: Mapped[str]
    resolved_at: Mapped[datetime | None]
    resolved_note: Mapped[str | None]

    lesson: Mapped["Lesson"] = relationship()


class Stage(StrEnum):
    DIARIZE = "diarize"
    TRANSCRIBE = "transcribe"
    POSTPROCESS = "postprocess"


class StageRunStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


class StageRun(Base):
    """m1-transcripts-plan.md §3: one attempt of one stage on one lesson, successful or
    not. Written when the attempt ends; an attempt killed midway leaves no row and is
    simply attempted again. M2 adds the LLM stages to the same table."""

    __tablename__ = "stage_runs"
    __table_args__ = (
        CheckConstraint(_in_enum("stage", Stage), name="stage"),
        CheckConstraint(_in_enum("status", StageRunStatus), name="status"),
        Index("ix_stage_runs_lesson_id_stage", "lesson_id", "stage"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"))
    stage: Mapped[Stage] = mapped_column(TextEnum(Stage))
    # The named transcription configuration; null for stages that have none (diarize).
    config_name: Mapped[str | None]
    status: Mapped[StageRunStatus] = mapped_column(TextEnum(StageRunStatus))
    # dict[str, Any]: the stage's own typed params model (DiarizationParams,
    # TranscriptionConfig, ...) dumped whole. Which one depends on `stage`, so the
    # column is opaque here; the stage validates it back into its model.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime]
    # The decoded length, when decoding got that far.
    audio_duration_ms: Mapped[int | None]
    git_sha: Mapped[str]
    git_dirty: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None]

    lesson: Mapped["Lesson"] = relationship()


class Diarization(Base):
    """m1-transcripts-plan.md §3, §5.2. Never updated except to move is_active; at most
    one active row per lesson. Stale, and treated as missing, once audio_hash no longer
    matches audio_files.content_hash."""

    __tablename__ = "diarizations"
    __table_args__ = (
        Index(
            "uq_diarizations_active_lesson_id",
            "lesson_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    stage_run_id: Mapped[int] = mapped_column(ForeignKey("stage_runs.id"), unique=True)
    audio_hash: Mapped[str]
    model_id: Mapped[str]
    # dict[str, Any]: DiarizationParams dumped whole, opaque at the database layer.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # dict[str, Any]: DiarizationOutput dumped whole (processing/diarization.py).
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship()
    stage_run: Mapped["StageRun"] = relationship()


class Transcription(Base):
    """m1-transcripts-plan.md §5.6: what a model said, as it came. Never updated. Effort 1
    is a whole lesson; a higher effort is the sections post-processing asked for, and
    points to the effort 1 row it adds to. Which row is current follows from audio_hash
    and the active diarization, so there is no is_active."""

    __tablename__ = "transcriptions"
    __table_args__ = (
        CheckConstraint("(effort = 1) = (whole_id IS NULL)", name="whole_id"),
        Index("ix_transcriptions_lesson_id_config_name", "lesson_id", "config_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"))
    stage_run_id: Mapped[int] = mapped_column(ForeignKey("stage_runs.id"), unique=True)
    diarization_id: Mapped[int] = mapped_column(ForeignKey("diarizations.id"), index=True)
    whole_id: Mapped[int | None] = mapped_column(ForeignKey("transcriptions.id"), index=True)
    audio_hash: Mapped[str]
    config_name: Mapped[str]
    model_id: Mapped[str]
    # dict[str, Any]: TranscriptionConfig dumped whole, opaque at the database layer.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    effort: Mapped[int]
    # dict[str, Any]: RawTranscription dumped whole (processing/transcript.py).
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class TranscriptReference(Base):
    """What was really said in a passage, written or picked by a person: what any
    transcription, of any model, is scored against (processing/reference_score.py). It
    belongs to the audio and refers to no transcription, so it outlives them all."""

    __tablename__ = "transcript_references"
    __table_args__ = (CheckConstraint("start_ms <= end_ms", name="span"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    audio_hash: Mapped[str]
    # Approximate: a model gives times to segments, not to words.
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    # The words beside the passage, to find it by.
    before: Mapped[str]
    after: Mapped[str]
    # Empty: nothing was said there. Null: a person listened and couldn't tell.
    text: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class EffortRequest(Base):
    """m1-transcripts-plan.md §5.6: a stretch of a lesson to do again with more effort.
    For any stage that has efforts, so `kind` and `reason` are the stage's own words.
    Open while done_run_id is null; post-processing replaces the open ones."""

    __tablename__ = "effort_requests"
    __table_args__ = (
        CheckConstraint("effort > 1", name="effort"),
        CheckConstraint(_in_enum("stage", Stage), name="stage"),
        Index("uq_effort_requests_section", "base_run_id", "effort", "kind", "start_ms", "end_ms", unique=True),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"), index=True)
    stage: Mapped[Stage] = mapped_column(TextEnum(Stage))
    # The run whose output is to be improved: for transcription, the effort 1 run.
    base_run_id: Mapped[int] = mapped_column(ForeignKey("stage_runs.id"))
    effort: Mapped[int]
    kind: Mapped[str]
    reason: Mapped[str]
    start_ms: Mapped[int]
    end_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    done_run_id: Mapped[int | None] = mapped_column(ForeignKey("stage_runs.id"), index=True)


class Transcript(Base):
    """m1-transcripts-plan.md §3, §5.6: what post-processing made of the transcriptions,
    and what everything later reads. Same rules as Diarization. A run with
    `--no-activate` inserts an inactive row, which is how configurations are compared
    without touching the active transcript."""

    __tablename__ = "transcripts"
    __table_args__ = (
        CheckConstraint(_in_enum("check_status", CheckStatus), name="check_status"),
        Index(
            "uq_transcripts_active_lesson_id",
            "lesson_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
        Index("ix_transcripts_lesson_id_config_name", "lesson_id", "config_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"))
    stage_run_id: Mapped[int] = mapped_column(ForeignKey("stage_runs.id"), unique=True)
    diarization_id: Mapped[int] = mapped_column(ForeignKey("diarizations.id"), index=True)
    # The effort 1 transcription it was made from; null for transcripts from before
    # post-processing was a step of its own.
    transcription_id: Mapped[int | None] = mapped_column(ForeignKey("transcriptions.id"), index=True)
    audio_hash: Mapped[str]
    config_name: Mapped[str]
    model_id: Mapped[str]
    # dict[str, Any]: TranscriptionConfig dumped whole, opaque at the database layer.
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # dict[str, Any]: WindowedTranscript dumped whole (processing/transcript.py).
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    check_status: Mapped[CheckStatus] = mapped_column(TextEnum(CheckStatus))
    is_active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    lesson: Mapped["Lesson"] = relationship()
    stage_run: Mapped["StageRun"] = relationship()
    diarization: Mapped["Diarization"] = relationship()
