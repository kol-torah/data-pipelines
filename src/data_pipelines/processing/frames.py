"""Frame energies: the one piece of audio analysis windowing needs. Its own module, so
windowing (and config.py, through TranscriptionConfig) don't import torch."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class FrameEnergies:
    """RMS level of consecutive frames, in dB relative to full scale. Frame `i` covers
    `[i * frame_ms, (i + 1) * frame_ms)`; a last partial frame is measured over what
    there is."""

    frame_ms: int
    db: np.ndarray  # 1-D float64

    def __len__(self) -> int:
        return len(self.db)
