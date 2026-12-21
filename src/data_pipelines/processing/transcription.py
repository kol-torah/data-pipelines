"""Windowed transcription (m1-transcripts-plan.md §5.3–§5.4).

`Transcriber` loads one named configuration once and transcribes many clips in batches.
`transcribe_lesson` does one lesson: windows from its diarization, every window
transcribed, problem windows retried with the fallback configuration, five clips
re-transcribed and found in the result, and a status.
"""

import copy
import hashlib
import time
from collections.abc import Callable
from typing import Any

import numpy as np
import torch
import transformers
from transformers import pipeline as hf_pipeline

from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio, clip, frame_energies
from data_pipelines.processing.text import clean
from data_pipelines.processing.transcript import CheckStatus, WindowCheck, WindowedSegment, WindowedTranscript
from data_pipelines.processing.transcript_checks import (
    RETRYABLE,
    CheckThresholds,
    RawSegment,
    choose_clip_points,
    match_clip,
    place_segments,
    speech_ms,
    transcript_status,
    window_problems,
    words_per_minute,
)
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import Window, make_windows


class Transcriber:
    def __init__(self, config: TranscriptionConfig) -> None:
        # The pipeline warns on every call that it was given a generation config next to
        # its own suppress-token defaults; nothing to act on.
        transformers.logging.set_verbosity_error()
        self.config = config
        self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
        self._asr = hf_pipeline(
            "automatic-speech-recognition",
            model=config.model_id,
            dtype=torch.float16 if self.device.startswith("cuda") else torch.float32,
            device=self.device,
        )
        # One explicit GenerationConfig, copied from the pipeline's own so it keeps the
        # Whisper-specific fields (suppress_tokens, ...) a fresh one wouldn't have, and
        # passed instead of loose kwargs that would collide with it.
        generation_config = copy.deepcopy(self._asr.generation_config)
        # Whisper-specific fields; GenerationConfig takes arbitrary kwargs, so its stub
        # doesn't declare them.
        generation_config.language = "he"  # type: ignore[attr-defined]
        generation_config.task = "transcribe"  # type: ignore[attr-defined]
        generation_config.num_beams = config.beam_size
        # dict[str, Any]: a passthrough into generate(), whose kwargs have no single
        # typed shape (a GenerationConfig here, a tensor for the prompt).
        self._generate_kwargs: dict[str, Any] = {"generation_config": generation_config}
        if config.initial_prompt:
            # The tokenizer returns a CPU tensor; generate() concatenates it with
            # decoder ids on the model's device. Pipeline.tokenizer is typed as a broad
            # union across pipeline kinds.
            self._generate_kwargs["prompt_ids"] = self._asr.tokenizer.get_prompt_ids(  # type: ignore[union-attr]
                config.initial_prompt, return_tensors="pt"
            ).to(self.device)

    def transcribe(self, clips: list[np.ndarray]) -> list[list[RawSegment]]:
        """Each clip (16 kHz mono, at most 30 s) → its segments, times relative to it."""
        if not clips:
            return []
        # A list of inputs is batched by the pipeline (batch_size); its __call__ stub only
        # declares the single-input form.
        outputs = self._asr(
            [{"raw": c, "sampling_rate": SAMPLE_RATE} for c in clips],  # type: ignore[arg-type]
            batch_size=self.config.batch_size,
            return_timestamps=True,
            generate_kwargs=self._generate_kwargs,
        )
        # With a list of inputs and return_timestamps, the pipeline returns one dict per
        # input with its "chunks"; its return type is a union over pipeline kinds.
        return [
            [
                RawSegment(
                    start_ms=None if chunk["timestamp"][0] is None else round(chunk["timestamp"][0] * 1000),
                    end_ms=None if chunk["timestamp"][1] is None else round(chunk["timestamp"][1] * 1000),
                    text=clean(chunk["text"]),
                )
                for chunk in output["chunks"]  # type: ignore[index]
            ]
            for output in outputs  # type: ignore[union-attr]
        ]


def clip_seed(lesson_id: int, audio_hash: str) -> int:
    """The same clip points for the same lesson and file, across reruns and configs."""
    return int.from_bytes(hashlib.sha256(f"{lesson_id}:{audio_hash}".encode()).digest()[:8], "big")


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
    """`fallback` is called only if a window needs a retry, so a pass whose lessons are
    all clean never loads the second model."""
    started = time.monotonic()
    config = transcriber.config
    windows = make_windows(turns, frame_energies(audio), audio.duration_ms, config.windowing)
    speech = {w.index: speech_ms(w, turns) for w in windows}
    raw = transcriber.transcribe([clip(audio, w.start_ms, w.end_ms) for w in windows])

    problems = {w.index: window_problems(w, raw[w.index], speech[w.index], thresholds) for w in windows}
    to_retry = [w for w in windows if RETRYABLE & set(problems[w.index])]
    checks: list[WindowCheck] = []
    if to_retry and fallback_name != config_name:
        retried = fallback().transcribe([clip(audio, w.start_ms, w.end_ms) for w in to_retry])
        for w, segments in zip(to_retry, retried):
            after = window_problems(w, segments, speech[w.index], thresholds)
            resolved = not (RETRYABLE & set(after))
            for problem in problems[w.index]:
                if problem in RETRYABLE:
                    checks.append(WindowCheck(window=w.index, problem=problem, retried_with=fallback_name, resolved=resolved))
            if resolved:
                raw[w.index] = segments
                problems[w.index] = after
    else:
        for w in to_retry:
            checks.extend(
                WindowCheck(window=w.index, problem=p, retried_with=None, resolved=False)
                for p in problems[w.index]
                if p in RETRYABLE
            )
    # Word rate is marked, not retried; judged on the text that is kept.
    checks.extend(
        WindowCheck(window=w.index, problem="word_rate", retried_with=None, resolved=False)
        for w in windows
        if "word_rate" in problems[w.index]
    )
    checks.sort(key=lambda c: (c.window, c.problem))

    segments = _number(windows, raw)
    points = choose_clip_points(windows, audio.duration_ms, seed, thresholds)
    clip_texts = transcriber.transcribe([clip(audio, at, at + thresholds.clip_ms) for at in points])
    clip_window = Window(index=-1, start_ms=0, end_ms=thresholds.clip_ms, source="uncovered", speakers=[])
    clip_checks = [
        match_clip(
            at,
            [(at + s, at + e, t) for s, e, t in place_segments(clip_window, clip_raw)],
            segments,
            thresholds,
        )
        for at, clip_raw in zip(points, clip_texts)
    ]

    return WindowedTranscript(
        config_name=config_name,
        config=config,
        windows=windows,
        segments=segments,
        window_checks=checks,
        clip_checks=clip_checks,
        decoded_duration_ms=audio.duration_ms,
        elapsed_s=time.monotonic() - started,
        device=transcriber.device,
    )


def status_of(transcript: WindowedTranscript, turns: list[DiarizationTurn], thresholds: CheckThresholds) -> CheckStatus:
    speech = {w.index: speech_ms(w, turns) for w in transcript.windows}
    rate = words_per_minute(transcript.segments, transcript.decoded_duration_ms)
    return transcript_status(transcript.window_checks, transcript.clip_checks, speech, thresholds, words_per_min=rate)


def _number(windows: list[Window], raw: list[list[RawSegment]]) -> list[WindowedSegment]:
    segments: list[WindowedSegment] = []
    for w in windows:
        for start, end, text in place_segments(w, raw[w.index]):
            segments.append(WindowedSegment(index=len(segments), window=w.index, start_ms=start, end_ms=end, text=text))
    return segments
