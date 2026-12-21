"""Decoding once to 16 kHz mono, and frame energies (m1-transcripts-plan.md §5.1)."""

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from data_pipelines.processing.audio import SAMPLE_RATE, clip, decode, frame_energies


def write_tone(path: Path, rate: int, channels: int, tone_s: float, silence_s: float) -> None:
    t = np.arange(int(rate * tone_s)) / rate
    tone = 0.5 * np.sin(2 * np.pi * 440 * t)
    mono = np.concatenate([tone, np.zeros(int(rate * silence_s))])
    sf.write(path, np.repeat(mono[:, None], channels, axis=1), rate)


@pytest.mark.parametrize(("rate", "channels"), [(44_100, 2), (48_000, 6), (16_000, 1), (8_000, 1)])
def test_decode_is_mono_16k_with_its_length_in_samples(tmp_path: Path, rate: int, channels: int) -> None:
    path = tmp_path / "a.wav"
    write_tone(path, rate, channels, tone_s=1.0, silence_s=0.55)
    audio = decode(path)
    assert audio.waveform.shape[0] == 1
    assert abs(audio.sample_count - round(1.55 * SAMPLE_RATE)) <= 32
    assert abs(audio.duration_ms - 1_550) <= 2


def test_frame_energies_tell_tone_from_silence(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    write_tone(path, 16_000, 1, tone_s=1.0, silence_s=0.55)
    energies = frame_energies(decode(path))
    assert energies.frame_ms == 100
    assert len(energies) == 16  # 15 whole frames and a half one
    # A 0.5 amplitude sine has an RMS of 0.354, about -9 dBFS.
    assert np.allclose(energies.db[:9], -9.03, atol=0.2)
    assert (energies.db[11:] < -100).all()


def test_clip_is_clamped_to_the_audio(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    write_tone(path, 16_000, 1, tone_s=1.0, silence_s=0.0)
    audio = decode(path)
    assert len(clip(audio, 500, 700)) == 3_200
    assert len(clip(audio, 900, 5_000)) == 1_600
    assert len(clip(audio, -100, 100)) == 1_600
    assert len(clip(audio, 2_000, 3_000)) == 0
