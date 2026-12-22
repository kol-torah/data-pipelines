"""The audio loop on one lesson without a database: transcribe, post-process, transcribe
what was asked for, until nothing is."""

from collections.abc import Callable

from data_pipelines.processing.audio import DecodedAudio
from data_pipelines.processing.postprocess import postprocess
from data_pipelines.processing.transcript import RawTranscription, WindowedTranscript
from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.transcription import Transcriber, transcribe_sections, transcribe_whole
from data_pipelines.processing.turns import DiarizationTurn


def transcribe_lesson(
    audio: DecodedAudio,
    turns: list[DiarizationTurn],
    *,
    config_name: str,
    transcriber: Transcriber,
    fallback_name: str,
    fallback: Callable[[], Transcriber],
    thresholds: CheckThresholds,
    seed: int,
) -> WindowedTranscript:
    whole = transcribe_whole(
        audio, turns, config_name=config_name, transcriber=transcriber, thresholds=thresholds, seed=seed
    )
    # What goes through the database is JSON; so does this.
    whole = RawTranscription.model_validate(whole.model_dump(mode="json"))
    retries: list[RawTranscription] = []
    max_effort = 1 if fallback_name == config_name else 2
    for _ in range(4):
        done = postprocess(whole, retries, turns, thresholds, max_effort=max_effort)
        if not done.requests:
            return done.transcript
        assert all(r.effort == 2 for r in done.requests)
        retries.append(
            transcribe_sections(audio, done.requests, config_name=fallback_name, transcriber=fallback(), effort=2)
        )
    raise AssertionError(f"still asking after {len(retries)} rounds")
