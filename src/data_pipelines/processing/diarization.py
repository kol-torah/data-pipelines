"""Speaker diarization with ivrit.ai's pyannote fine-tune (documents/pipelines/audio.md).

Loading is separate from running, so a pass loads the model once and diarizes many
lessons. Written fresh from what the old lab's diarize job learned:

- The audio is handed over as a waveform, never as a path. pyannote.audio 4.x decodes
  paths with torchcodec and then crops to the container's declared length, which for
  lossy formats can disagree with what decodes by a few hundred samples and raises.
  A waveform has only its samples (pyannote's own documented workaround,
  pyannote/audio/core/io.py).
- It is the 16 kHz mono decode of processing/audio.py, the one every stage times
  against. pyannote works at 16 kHz anyway.
- An HF token is required even though this checkpoint is ungated: pyannote.audio 4.x's
  SpeakerDiarization unconditionally loads a gated PLDA component (design.md §3).
"""

import time
import warnings
from collections.abc import Callable

import numpy as np
import torch
from pyannote.audio import Pipeline

from data_pipelines.processing.audio import SAMPLE_RATE, DecodedAudio
from data_pipelines.processing.diarization_result import DiarizationOutput, DiarizationParams, SpeakerEmbedding
from data_pipelines.processing.turns import DiarizationTurn

__all__ = ["DiarizationOutput", "DiarizationParams", "Diarizer", "SpeakerEmbedding"]


# Two warnings pyannote prints on every run, neither actionable: that it turned TF32 off
# for reproducibility (which is what we want), and a std() over a single frame inside its
# embedding pooling, for very short speech stretches.
warnings.filterwarnings("ignore", message="TensorFloat-32", module="pyannote")
warnings.filterwarnings("ignore", message=r"std\(\): degrees of freedom", category=UserWarning)


class Diarizer:
    def __init__(self, params: DiarizationParams, hf_token: str) -> None:
        self.params = params
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        pipeline = Pipeline.from_pretrained(params.model_id, token=hf_token)
        if pipeline is None:
            raise RuntimeError(f"pyannote.audio could not load pipeline {params.model_id!r}")
        pipeline.to(self.device)
        self._pipeline = pipeline

    def run(
        self, audio: DecodedAudio, on_progress: Callable[[str, int, int], None] = lambda part, done, total: None
    ) -> DiarizationOutput:
        """`on_progress` gets the part of the work ("segmentation", then "embeddings"), and
        how much of it is done, of how much."""

        # pyannote's own way to follow its progress. It also calls it when a part ends,
        # with no numbers.
        def hook(
            part: str, artifact: object, file: object = None, total: int | None = None, completed: int | None = None
        ) -> None:
            if total is not None and completed is not None:
                on_progress(part, completed, total)

        start = time.monotonic()
        output = self._pipeline({"waveform": audio.waveform, "sample_rate": SAMPLE_RATE}, hook=hook)
        elapsed_s = time.monotonic() - start

        # pyannote.audio 4.x returns a DiarizeOutput: the Annotation with overlapping
        # turns, an exclusive variant, and per-speaker embeddings in labels() order.
        # Its stubs type the call's result loosely.
        annotation = output.speaker_diarization  # type: ignore[attr-defined]
        turns = [
            DiarizationTurn(start_ms=round(turn.start * 1000), end_ms=round(turn.end * 1000), speaker=speaker)
            for turn, _, speaker in annotation.itertracks(yield_label=True)
        ]
        vectors = output.speaker_embeddings  # type: ignore[attr-defined]
        embeddings = [
            SpeakerEmbedding(
                speaker=label,
                vector=(
                    None
                    if vectors is None or i >= len(vectors) or not np.any(vectors[i])
                    else [float(x) for x in vectors[i]]
                ),
            )
            for i, label in enumerate(annotation.labels())
        ]
        return DiarizationOutput(
            turns=turns,
            embeddings=embeddings,
            decoded_duration_ms=audio.duration_ms,
            model_id=self.params.model_id,
            params=self.params,
            elapsed_s=elapsed_s,
            device=str(self.device),
        )
