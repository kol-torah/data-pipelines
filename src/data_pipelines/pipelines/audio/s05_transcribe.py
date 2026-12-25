"""Stage 5: diarization, then every transcription, of one lesson
(documents/pipelines/audio.md). Run through run.py.

Each step is stored as soon as it is done, so an interruption loses one step of one
lesson. A failed step is a failed stage run.
"""

import traceback
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from data_pipelines.config import AudioSettings
from data_pipelines.db import Diarization, Stage
from data_pipelines.pipelines.audio.progress import RunTracker, now
from data_pipelines.pipelines.audio.state import (
    Attempt,
    LessonJob,
    LessonWork,
    current_diarization,
    current_transcription,
    record_diarization,
    record_failure,
    record_transcription,
)
from data_pipelines.pipelines.discover.storage import download_from_bucket
from data_pipelines.processing.audio import DecodedAudio, decode
from data_pipelines.processing.diarization import Diarizer
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams
from data_pipelines.processing.transcript import RawTranscription
from data_pipelines.processing.transcript_checks import check, missed_speech
from data_pipelines.processing.transcription import Transcriber, clip_seed, transcribe_lesson
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn


class StepsFailed(Exception):
    """Already recorded as failed stage runs."""


def _brief(error: Exception) -> str:
    """One line for the terminal; the stage run has the traceback."""
    return f"{type(error).__name__}: {error}".split("\n")[0][:200]


def cached_audio(job: LessonJob, cache_root: Path) -> Path:
    """The lesson's stored file in the local cache, fetched from the bucket first if the
    cache doesn't have it. Downloaded under a temporary name, so an interrupted fetch
    never leaves a partial file where a whole one is expected."""
    path = cache_root / job.storage_key
    if not path.exists():
        partial = path.with_name(path.name + ".partial")
        download_from_bucket(job.storage_key, partial)
        partial.rename(path)
    return path


class LessonProcessor:
    """Holds the models: all that `work` needs, loaded before the first lesson, so one that
    can't be loaded stops the run instead of failing its lessons."""

    def __init__(
        self,
        session: Session,
        audio_settings: AudioSettings,
        work: Sequence[LessonWork],
        *,
        hf_token: str,
        cache_root: Path,
        git_sha: str,
        git_dirty: bool,
        tracker: RunTracker,
    ) -> None:
        self._session = session
        self._settings = audio_settings
        self._cache_root = cache_root
        self._git = (git_sha, git_dirty)
        self._tracker = tracker
        # Called whenever the tracker has something new to show.
        self.on_step: Callable[[], None] = lambda: None
        self._diarizer: Diarizer | None = None
        if any(w.diarize for w in work):
            print(f"loading {audio_settings.diarization_model}")
            self._diarizer = Diarizer(DiarizationParams(model_id=audio_settings.diarization_model), hf_token)
        self._transcribers: dict[str, Transcriber] = {}
        for name in audio_settings.transcriptions:
            if any(name in w.transcribe for w in work):
                config = audio_settings.transcription_configs[name]
                print(f"loading {config.model_id}")
                self._transcribers[name] = Transcriber(config, hf_token)

    def process(self, work: LessonWork) -> str:
        """Does and stores the lesson's steps, and says what came of them. A transcription
        that fails doesn't stop the next; then the lesson ends in StepsFailed."""
        job = work.job
        # Loaded once for all the steps, and part of whichever is first.
        audio: DecodedAudio | None = None

        def decoded() -> DecodedAudio:
            nonlocal audio
            if audio is None:
                audio = decode(cached_audio(job, self._cache_root))
            return audio

        errors: list[str] = []
        if work.diarize:
            assert self._diarizer is not None
            params = self._diarizer.params
            started = now()
            try:
                output = self._diarizer.run(
                    decoded(), lambda part, done, total: self._show(f"diarize: {part}", done, total)
                )
                record_diarization(self._session, job, output, Attempt(started, now(), *self._git))
            except Exception as error:  # noqa: BLE001 — recorded; without turns there is nothing to transcribe
                self._failed(job, Stage.DIARIZE, None, params, started, audio, error)
                raise StepsFailed(f"diarize: {_brief(error)}") from error
            self._finished("diarize", started)

        diarization = current_diarization(self._session, job.lesson_id)
        if diarization is None:
            raise StepsFailed("the lesson's file changed while it was being worked on")
        diarization_id = diarization.id
        turns = DiarizationOutput.model_validate(diarization.result).turns
        # Or the transaction stays open for as long as the model works.
        self._session.commit()

        for name in work.transcribe:
            transcriber, step = self._transcribers[name], f"transcribe: {name}"
            started = now()
            try:
                raw = transcribe_lesson(
                    decoded(),
                    turns,
                    config_name=name,
                    transcriber=transcriber,
                    thresholds=self._settings.checks,
                    seed=clip_seed(job.lesson_id, job.content_hash),
                    on_progress=lambda done, total, step=step: self._show(step, done, total),
                )
                record_transcription(self._session, job, diarization_id, raw, Attempt(started, now(), *self._git))
            except Exception as error:  # noqa: BLE001 — recorded, and the next model gets its turn
                self._failed(job, Stage.TRANSCRIBE, name, transcriber.config, started, audio, error)
                errors.append(f"{step}: {_brief(error)}")
                continue
            self._finished(step, started)
        if errors:
            raise StepsFailed("; ".join(errors))

        return self._what_came_of_it(diarization, turns)

    def _what_came_of_it(self, diarization: Diarization, turns: list[DiarizationTurn]) -> str:
        """By everything stored for the lesson, including what earlier runs did."""
        checks = self._settings.checks
        rows = [current_transcription(self._session, diarization, name) for name in self._settings.transcriptions]
        said = [RawTranscription.model_validate(row.result) for row in rows if row is not None]
        self._session.commit()
        notes = [f"{len({t.speaker for t in turns})} speakers"]
        missed = missed_speech(turns, said, checks)
        if missed:
            notes.append(f"{sum(end - start for start, end in missed) / 1000:.0f} s of speech without text")
        notes += [f"{raw.config_name}: {problem}" for raw in said for problem in check(raw, checks).problems(checks)]
        return ", ".join(notes)

    def _show(self, label: str, done: int, total: int) -> None:
        self._tracker.step(label, done, total)
        self.on_step()

    def _finished(self, step: str, started: datetime) -> None:
        self._tracker.finish_step(step, (now() - started).total_seconds())
        self.on_step()

    def _failed(
        self,
        job: LessonJob,
        stage: Stage,
        config_name: str | None,
        params: DiarizationParams | TranscriptionConfig,
        started: datetime,
        audio: DecodedAudio | None,
        error: Exception,
    ) -> None:
        record_failure(
            self._session,
            job.lesson_id,
            stage,
            config_name,
            params.model_dump(mode="json"),
            Attempt(started, now(), *self._git),
            audio.duration_ms if audio is not None else None,
            "".join(traceback.format_exception(error)),
        )
