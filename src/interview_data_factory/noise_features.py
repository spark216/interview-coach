"""Fixed two-second log-Mel input for the optional noise stress experiment."""
from __future__ import annotations

from functools import lru_cache

import numpy as np


RATE = 16_000
SAMPLES = 2 * RATE
BANDS, FRAMES = 40, 198


@lru_cache(maxsize=1)
def _frontend():
    hz = np.fft.rfftfreq(512, d=1 / RATE)
    lo, hi = 2595 * np.log10(1 + np.array([60, 7800]) / 700)
    edges = 700 * (10 ** (np.linspace(lo, hi, BANDS + 2) / 2595) - 1)
    mel = np.empty((len(hz), BANDS), dtype=np.float32)
    for index in range(BANDS):
        left, center, right = edges[index:index + 3]
        mel[:, index] = np.maximum(0, np.minimum((hz - left) / (center - left),
                                                  (right - hz) / (right - center)))
    mel /= mel.sum(axis=0)
    return np.hanning(400).astype(np.float32), mel


def features(pcm: np.ndarray) -> np.ndarray:
    """Float waveform at 16 kHz, mono. Absolute gain is removed per excerpt."""
    if pcm.shape != (SAMPLES,) or not np.isfinite(pcm).all():
        raise ValueError("Expected one finite two-second waveform")
    window, mel = _frontend()
    frames = np.lib.stride_tricks.sliding_window_view(pcm.astype(np.float32, copy=False), 400)[::160]
    spectrum = np.fft.rfft(frames * window, 512)
    power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32)
    filtered = np.einsum("tf,fm->tm", power, mel, optimize=False)
    db = 10 * np.log10(np.maximum(filtered, 1e-10))
    return np.ascontiguousarray(((db - db.mean()) / 20).T, dtype=np.float32)


def energy_score(pcm: np.ndarray) -> float:
    """Simple reference. Steady background reduces the spread of frame power."""
    power = np.mean(pcm.reshape(-1, 160) ** 2, axis=1)
    p10, p90 = np.percentile(10 * np.log10(np.maximum(power, 1e-10)), [10, 90])
    return float(p10 - p90)


class PackedLogMel:
    """One serial replay owns the scratch arrays. Every returned feature matrix is independent."""

    def __init__(self):
        self._packed = np.zeros((FRAMES, 512), dtype=np.float32)
        self._power = np.empty((FRAMES, 257), dtype=np.float32)

    def __call__(self, pcm: np.ndarray) -> np.ndarray:
        if pcm.shape != (SAMPLES,) or not np.isfinite(pcm).all():
            raise ValueError("Expected one finite two-second waveform")
        window, mel = _frontend()
        frames = np.lib.stride_tricks.sliding_window_view(pcm.astype(np.float32, copy=False), 400)[::160]
        # Overwrite all windowed samples. The remaining 112 columns stay zero.
        np.multiply(frames, window, out=self._packed[:, :400])
        spectrum = np.fft.rfft(self._packed)
        np.square(spectrum.real, out=spectrum.real)
        np.square(spectrum.imag, out=spectrum.imag)
        # Cast only after addition, including on NumPy versions with complex128 FFTs.
        np.add(spectrum.real, spectrum.imag, out=self._power)
        db = 10 * np.log10(np.maximum(self._power @ mel, 1e-10))
        return np.ascontiguousarray(((db - db.mean()) / 20).T, dtype=np.float32)


def packed_features(pcm: np.ndarray) -> np.ndarray:
    """Stateless single-window entry point for the standalone frontend benchmark."""
    return PackedLogMel()(pcm)
