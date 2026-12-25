"""Building a lesson's combined text from what is stored in the database."""

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from data_pipelines.db.models import AudioFile, Diarization, Lesson, Transcription
from data_pipelines.processing.compare import TimedText
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.reference_score import whole_segments
from data_pipelines.processing.transcript import RawTranscription
from data_pipelines.splitting.prompt import Transcripts
from data_pipelines.splitting.settings import SplittingSettings
from data_pipelines.splitting.text import LessonText, build_lines


def lesson_text(db: Session, lesson_id: int, settings: SplittingSettings) -> tuple[LessonText, Transcripts]:
    lesson = db.get_one(Lesson, lesson_id, options=[joinedload(Lesson.series)])
    diarization = db.scalar(select(Diarization).where(Diarization.lesson_id == lesson_id, Diarization.is_active))
    if diarization is None:
        raise ValueError(f"lesson {lesson_id} has no diarization")

    def segments(config_name: str) -> list[TimedText]:
        row = db.scalar(
            select(Transcription)
            .join(AudioFile, AudioFile.lesson_id == Transcription.lesson_id)
            .where(
                Transcription.lesson_id == lesson_id,
                Transcription.config_name == config_name,
                Transcription.diarization_id == diarization.id,
                Transcription.effort == 1,
                Transcription.audio_hash == AudioFile.content_hash,
            )
            .order_by(Transcription.id.desc())
            .limit(1)
        )
        if row is None:
            raise ValueError(f"lesson {lesson_id} has no transcription by {config_name}")
        return whole_segments(RawTranscription.model_validate(row.result))

    transcripts = Transcripts(main=segments(settings.main), second=segments(settings.second) if settings.second else [])
    turns = DiarizationOutput.model_validate(diarization.result).turns
    text = LessonText(
        lesson_id=lesson_id,
        series_slug=lesson.series.slug,
        main=settings.main,
        second=settings.second,
        lines=build_lines(transcripts.main, transcripts.second, turns),
    )
    return text, transcripts
