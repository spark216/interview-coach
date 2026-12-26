"""Data and controls for the level-invariant, synthetic noise experiment."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from interview_data_factory.noise_features import RATE, SAMPLES, energy_score, features
from scripts.noise_lab_data import read_source


NOISE = ("white", "pink", "fan", "modulated")
LEVELS = (-10, -5, 0, 10, 15, 20)


def noise_waveform(kind, rng):
    white = rng.standard_normal(SAMPLES)
    time = np.arange(SAMPLES) / RATE
    if kind == "white":
        return white
    if kind == "pink":
        hz = np.fft.rfftfreq(SAMPLES, 1 / RATE)
        return np.fft.irfft(np.fft.rfft(white) / np.sqrt(np.maximum(hz, 40)), SAMPLES)
    if kind == "fan":
        fundamental = rng.uniform(65, 155)
        hum = sum(np.sin(2 * np.pi * time * k * fundamental + rng.uniform(0, 2 * np.pi)) / k for k in (1, 2, 3))
        return .2 * white + hum
    if kind == "modulated":
        angle = 2 * np.pi * (time * rng.uniform(.8, 3.2) + rng.random())
        return white * (.05 + .95 * (.5 + .5 * np.sin(angle)) ** 2)
    if kind == "interrupted":
        # Training intervention. Hard gates differ from smooth test bursts.
        mask = np.zeros(SAMPLES)
        for _ in range(rng.integers(2, 9)):
            width = rng.integers(320, 2881)
            start = rng.integers(0, SAMPLES - width)
            mask[start:start + width] = rng.uniform(.3, 1)
        return white * (mask + rng.uniform(.002, .025))
    if kind == "bursts":
        # Held out of training, threshold selection and quantization calibration.
        impulses = np.zeros(len(time))
        for center in rng.uniform(0, 2, 5):
            impulses += np.exp(-.5 * ((time - center) / rng.uniform(.012, .05)) ** 2)
        return white * (.01 + impulses)
    if kind == "taps":
        signal = np.zeros(len(time))
        for center in rng.uniform(.05, 1.8, 6):
            t = np.maximum(0, time - center)
            decay = np.exp(-t / rng.uniform(.018, .075)) * (time >= center)
            signal += decay * (np.sin(2 * np.pi * t * rng.uniform(400, 1800)) + .4 * white)
        return signal + .005 * white
    if kind == "sweep":
        phase = time * rng.uniform(120, 240) + time ** 2 * rng.uniform(300, 600)
        return np.sin(2 * np.pi * phase) + .05 * white
    raise ValueError("Unknown noise family")


def mix(signal, noise, db, target_db):
    """Keep the same noise shape across SNR pairs. Check the final PCM16."""
    s, n = np.linalg.norm(signal), np.linalg.norm(noise)
    if not s > 0 or not n > 0:
        raise ValueError("Nonzero speech and noise are required")
    noisy = signal + noise * (s / n * 10 ** (-db / 20))
    gain = min(.95 / np.max(np.abs(noisy)), 10 ** (target_db / 20) / np.sqrt(np.mean(noisy**2)))
    wave = np.rint(noisy * (32768 * gain)) / 32768
    measured = 20 * np.log10(gain * s / np.linalg.norm(wave - gain * signal))
    if not abs(measured - db) < .1:
        raise ValueError("SNR out of tolerance after PCM16 conversion")
    return wave.astype(np.float32)


@dataclass
class Examples:
    x: np.ndarray
    y: np.ndarray
    energy: np.ndarray
    source: np.ndarray
    # Store only evaluation waveforms for measuring the CPU frontend.
    waves: list


def _source_windows(root: Path, split: str, seen: set[str], *, transients: bool = False):
    """Keep one RNG stream for the split, yielding one source's windows at a time."""
    if transients and split != "train":
        raise ValueError("Transient replacements are limited to training")
    sources = read_source(root, split, seen)
    rng = np.random.default_rng({"train": 255, "dev": 257, "eval": 259, "verify": 261}[split])
    replacement = np.random.default_rng(8851)
    extra = {"eval": ("bursts",), "verify": ("bursts", "taps", "sweep")}.get(split, ())
    for index, blob in enumerate(sources):
        rows = {"matched": []}
        if extra:
            rows.update({kind: [] for kind in (*extra, "clean")})
        waveform = np.frombuffer(blob, dtype="<i2").astype(np.float64) / 32768
        span = len(waveform) - SAMPLES
        starts = rng.integers(0, span + 1, 3) if split == "train" else [span // 2]
        for crop, start in enumerate(starts):
            signal = waveform[start:start + SAMPLES]
            if extra:
                rows["clean"].append((signal.astype(np.float32), 0, index))
            for slot, kind in enumerate(NOISE + extra):
                noise = noise_waveform(kind, rng)
                if transients and slot == (index + crop) % len(NOISE):
                    noise = noise_waveform("interrupted", replacement)
                group = kind if kind in extra else "matched"
                gain_db = rng.uniform(-32, -22)
                for level in LEVELS:
                    clip = mix(signal, noise, level, gain_db)
                    rows[group].append((clip, int(level <= 0), index))
        yield rows


def _examples(cases, extract, keep_waves: bool) -> Examples:
    waves, labels, indices = zip(*cases)
    return Examples(np.stack([extract(wave) for wave in waves]),
                    np.asarray(labels, dtype=np.int64),
                    np.asarray([energy_score(wave) for wave in waves]),
                    np.asarray(indices), list(waves) if keep_waves else [])


def verify_batches(root: Path, seen: set[str], *, extract=features):
    """Emit the five conditions for each source without saving their waveforms."""
    for rows in _source_windows(root, "verify", seen):
        for group, cases in rows.items():
            yield group, _examples(cases, extract, False)
        # Release these clips before requesting the next source from the generator.
        del rows, cases


def build(root: Path, split: str, seen: set[str], *, transients: bool = False,
          extract=features, keep_waves=True) -> dict[str, Examples]:
    rows = {}
    for source in _source_windows(root, split, seen, transients=transients):
        for group, cases in source.items():
            rows.setdefault(group, []).extend(cases)
    retain = keep_waves and split in ("eval", "verify")
    return {group: _examples(cases, extract, retain) for group, cases in rows.items()}


@dataclass
class WindowCounts:
    """Pool integer counts before rounding the accuracy, even for uneven batches."""
    windows: int = 0
    high_noise: int = 0
    miss: int = 0
    false_alarm: int = 0

    def add(self, scores, labels, threshold):
        if (scores.ndim != 1 or scores.shape != labels.shape or not len(scores) or not np.isfinite(scores).all()
                or not np.isfinite(threshold) or not np.isin(labels, [0, 1]).all()):
            raise ValueError("Invalid scores or labels")
        flagged, positive = scores.astype(np.float64) >= threshold, labels == 1
        self.windows += len(scores)
        self.high_noise += int(positive.sum())
        self.miss += int((positive & ~flagged).sum())
        self.false_alarm += int((~positive & flagged).sum())

    def report(self) -> dict:
        if not self.windows:
            raise ValueError("Expected verification windows")
        return {"windows": self.windows, "high_noise": self.high_noise,
                "miss": self.miss, "false_alarm": self.false_alarm,
                "accuracy": round(1 - (self.miss + self.false_alarm) / self.windows, 6)}


def counts(scores, labels, threshold):
    total = WindowCounts()
    total.add(scores, labels, threshold)
    return total.report()


def choose_threshold(dev_scores, labels):
    """Minimize errors on balanced dev windows. Resolve ties near the median."""
    if int(labels.sum()) * 2 != len(labels):
        raise ValueError("Threshold selection requires a balanced development set")
    counts(dev_scores, labels, 0.)
    values = np.unique(np.asarray(dev_scores, dtype=np.float64))
    candidates = np.r_[values[0], (values[1:] + values[:-1]) / 2, np.nextafter(values[-1], np.inf)]
    errors = ((dev_scores[:, None].astype(np.float64) >= candidates) != labels[:, None]).sum(axis=0)
    best = candidates[errors == errors.min()]
    return float(best[np.argmin(abs(best - np.median(dev_scores)))])
