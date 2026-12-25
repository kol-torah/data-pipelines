"""Windowed transcription (documents/pipelines/audio.md): the model part.

`Transcriber` loads one named configuration once and transcribes many clips in batches;
`transcribe_lesson` does a lesson with it, and returns everything the model said.
"""

import copy
import hashlib
import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import numpy as np
import torch
import transformers
from transformers import pipeline as hf_pipeline

from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio, clip, frame_energies
from data_pipelines.processing.text import clean
from data_pipelines.processing.transcript import RawSection, RawSegment, RawTranscription, Section, SectionKind
from data_pipelines.processing.transcript_checks import CheckThresholds, choose_clip_points
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.processing.windows import make_windows


class Transcriber:
    def __init__(self, config: TranscriptionConfig, hf_token: str) -> None:
        # The pipeline warns on every call that it was given a generation config next to
        # its own suppress-token defaults; nothing to act on.
        transformers.logging.set_verbosity_error()
        self.config = config
        self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
        self._asr = hf_pipeline(
            "automatic-speech-recognition",
            model=config.model_id,
            token=hf_token,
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

    def transcribe(self, clips: Sequence[np.ndarray]) -> Iterator[list[RawSegment]]:
        """Each clip (16 kHz mono, at most 30 s) → its segments, times relative to it, a
        batch at a time."""
        # Given a generator, the pipeline batches it the same as a list and returns each
        # result when its batch is done. Its __call__ stub only declares the single-input form.
        outputs = self._asr(
            ({"raw": c, "sampling_rate": SAMPLE_RATE} for c in clips),  # type: ignore[arg-type]
            batch_size=self.config.batch_size,
            return_timestamps=True,
            generate_kwargs=self._generate_kwargs,
        )
        for output in outputs:  # type: ignore[union-attr]
            yield [
                RawSegment(
                    start_ms=None if chunk["timestamp"][0] is None else round(chunk["timestamp"][0] * 1000),
                    end_ms=None if chunk["timestamp"][1] is None else round(chunk["timestamp"][1] * 1000),
                    text=clean(chunk["text"]),
                )
                for chunk in output["chunks"]  # type: ignore[index]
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
    thresholds: CheckThresholds,
    seed: int,
    on_progress: Callable[[int, int], None] = lambda done, total: None,
) -> RawTranscription:
    """Windows from the diarization, every window transcribed, and the clips the timing is
    checked with. `on_progress` gets how many sections are done, of how many."""
    started = time.monotonic()
    windows = make_windows(turns, frame_energies(audio), audio.duration_ms, transcriber.config.windowing)
    sections = [Section(kind=SectionKind.WINDOW, start_ms=w.start_ms, end_ms=w.end_ms) for w in windows]
    # Apart from the windows, so a clip is never batched with the window it checks.
    clips = [
        Section(kind=SectionKind.CLIP, start_ms=at, end_ms=at + thresholds.clip_ms)
        for at in choose_clip_points(windows, audio.duration_ms, seed, thresholds)
    ]
    total = len(sections) + len(clips)
    on_progress(0, total)
    heard: list[RawSection] = []
    for group in (sections, clips):
        if not group:
            continue
        said = transcriber.transcribe([clip(audio, s.start_ms, s.end_ms) for s in group])
        for section, segments in zip(group, said, strict=True):
            heard.append(RawSection(**section.model_dump(), segments=segments))
            on_progress(len(heard), total)
    return RawTranscription(
        config_name=config_name,
        config=transcriber.config,
        windows=windows,
        sections=heard,
        decoded_duration_ms=audio.duration_ms,
        elapsed_s=time.monotonic() - started,
        device=transcriber.device,
    )
