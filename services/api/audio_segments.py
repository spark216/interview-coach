from __future__ import annotations

import array
import io
import sys
import wave
from collections.abc import Iterator
from dataclasses import dataclass


SAMPLE_RATE = 16000
MAX_SEGMENT_SECONDS = 30
MAX_SEGMENTED_SECONDS = 120
_PAUSE_SEARCH_FRAMES = 5 * SAMPLE_RATE
_WINDOW_FRAMES = SAMPLE_RATE // 50
_MIN_PAUSE_FRAMES = SAMPLE_RATE // 5
_QUIET_PEAK = 250


@dataclass(frozen=True)
class AudioSegment:
    start_ms: int
    end_ms: int
    wav_bytes: bytes


def _cut_at_pause(samples: array.array[int], limit: int) -> int:
    """Pick the midpoint of the last quiet run near the hard limit."""
    quiet_start = None
    cut = limit
    for start in range(limit - _PAUSE_SEARCH_FRAMES, limit, _WINDOW_FRAMES):
        end = min(start + _WINDOW_FRAMES, limit)
        if max(abs(sample) for sample in samples[start:end]) > _QUIET_PEAK:
            quiet_start = None
            continue
        if quiet_start is None:
            quiet_start = start
        if end - quiet_start >= _MIN_PAUSE_FRAMES:
            cut = (quiet_start + end) // 2
    return cut


def split_wav(wav_bytes: bytes) -> Iterator[AudioSegment]:
    """Split validated 16 kHz mono PCM16 without dropping or duplicating frames."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as source:
        frames = source.getnframes()
        pcm = source.readframes(frames)
    samples = array.array("h", pcm)
    if sys.byteorder != "little":
        samples.byteswap()

    start = 0
    while start < frames:
        limit = min(start + MAX_SEGMENT_SECONDS * SAMPLE_RATE, frames)
        end = _cut_at_pause(samples, limit) if limit < frames else limit
        if 0 < frames - end < _WINDOW_FRAMES:
            end = frames - _WINDOW_FRAMES
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as target:
            target.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
            target.writeframes(pcm[start * 2:end * 2])
        start_ms = round(start * 1000 / SAMPLE_RATE)
        end_ms = max(start_ms + 1, round(end * 1000 / SAMPLE_RATE))
        yield AudioSegment(start_ms, end_ms, buffer.getvalue())
        start = end
