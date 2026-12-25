"""Building a lesson's combined text from what is stored in the database."""

from sqlalchemy.orm import Session, joinedload

from data_pipelines.db.models import Lesson
from data_pipelines.pipelines.audio.state import current_diarization, current_transcription
from data_pipelines.processing.diarization_result import DiarizationOutput
from data_pipelines.processing.transcript import RawTranscription, TimedText
from data_pipelines.splitting.prompt import Transcripts
from data_pipelines.splitting.settings import SplittingSettings
from data_pipelines.splitting.text import LessonText, build_lines


def lesson_text(db: Session, lesson_id: int, settings: SplittingSettings) -> tuple[LessonText, Transcripts]:
    lesson = db.get_one(Lesson, lesson_id, options=[joinedload(Lesson.series)])
    diarization = current_diarization(db, lesson_id)
    if diarization is None:
        raise ValueError(f"lesson {lesson_id} has no diarization")

    def segments(config_name: str) -> list[TimedText]:
        row = current_transcription(db, diarization, config_name)
        if row is None:
            raise ValueError(f"lesson {lesson_id} has no transcription by {config_name}")
        return RawTranscription.model_validate(row.result).segments()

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
