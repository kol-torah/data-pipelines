"""Decode a stored audio file once, for every audio stage (m1-transcripts-plan.md §5.1).

Every time in the audio stages is milliseconds on this decode: 16 kHz mono, its length
counted in samples. `audio_files.duration_s` is a container probe and is not used for
timing (qa-preprocessing-plan.md §2.4: lesson 2210's disagreed).
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch

# torchcodec's documented public import path; its __init__ re-exports without __all__,
# so pyright reads it as private.
from torchcodec.decoders import AudioDecoder  # type: ignore[attr-defined]

SAMPLE_RATE = 16_000

# Frame length for energy measurements: splitting long regions and finding speech that
# diarization missed (§5.3).
ENERGY_FRAME_MS = 100

# Floor for silent frames, so digital silence is a number rather than -inf.
_SILENCE_DB = -120.0


@dataclass(frozen=True)
class DecodedAudio:
    # (1, samples), float32 in [-1, 1], mono at SAMPLE_RATE. The shape pyannote takes.
    waveform: torch.Tensor

    @property
    def sample_count(self) -> int:
        return self.waveform.shape[-1]

    @property
    def duration_ms(self) -> int:
        return samples_to_ms(self.sample_count)


@dataclass(frozen=True)
class FrameEnergies:
    """RMS level of consecutive frames, in dB relative to full scale. Frame `i` covers
    `[i * frame_ms, (i + 1) * frame_ms)`; a last partial frame is measured over what
    there is."""

    frame_ms: int
    db: np.ndarray  # 1-D float64

    def __len__(self) -> int:
        return len(self.db)


def samples_to_ms(samples: int) -> int:
    return round(samples * 1000 / SAMPLE_RATE)


def ms_to_samples(ms: int) -> int:
    return round(ms * SAMPLE_RATE / 1000)


def decode(path: Path) -> DecodedAudio:
    """Decode, downmix and resample in one pass.

    torchcodec rather than soundfile, because libsndfile can't read m4a (AAC) and the
    catalogue has some. Downmixed and resampled by the decoder itself: some m4a files are
    6-channel 48 kHz, and an hour of that is several GB of float32 before it could be
    averaged here. A full decode also has no duration-probe problem: the container's
    declared length can disagree with what decodes, and here there are only samples.
    """
    samples = AudioDecoder(str(path), sample_rate=SAMPLE_RATE, num_channels=1).get_all_samples()
    if samples.sample_rate != SAMPLE_RATE:
        raise RuntimeError(f"{path}: decoded at {samples.sample_rate} Hz, asked for {SAMPLE_RATE}")
    waveform = samples.data.to(torch.float32)
    if waveform.shape[0] != 1:
        raise RuntimeError(f"{path}: decoded {waveform.shape[0]} channels, asked for 1")
    return DecodedAudio(waveform=waveform.contiguous())


def frame_energies(audio: DecodedAudio, frame_ms: int = ENERGY_FRAME_MS) -> FrameEnergies:
    samples = audio.waveform[0].to(torch.float64).numpy()
    frame_len = ms_to_samples(frame_ms)
    count = -(-len(samples) // frame_len)  # ceiling
    padded = np.zeros(count * frame_len)
    padded[: len(samples)] = samples
    squares = (padded**2).reshape(count, frame_len).sum(axis=1)
    # The last frame is averaged over its real samples only, not the zero padding.
    lengths = np.full(count, frame_len, dtype=np.float64)
    if count and len(samples) % frame_len:
        lengths[-1] = len(samples) % frame_len
    rms = np.sqrt(squares / lengths)
    with np.errstate(divide="ignore"):
        db = 20 * np.log10(rms)
    return FrameEnergies(frame_ms=frame_ms, db=np.maximum(db, _SILENCE_DB))


def clip(audio: DecodedAudio, start_ms: int, end_ms: int) -> np.ndarray:
    """The samples of `[start_ms, end_ms)` as a 1-D float32 array, clamped to the audio."""
    start = max(0, ms_to_samples(start_ms))
    end = min(audio.sample_count, ms_to_samples(end_ms))
    return audio.waveform[0, start:max(start, end)].numpy()
