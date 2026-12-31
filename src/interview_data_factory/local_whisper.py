"""Offline faster-whisper adapter for the shared context engine and paired runner.

Model libraries are optional. Importing this module does not initialize CUDA.
"""
from __future__ import annotations

import copy
import hashlib
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Callable, Iterator

from .asr_router import inspect_wav, read_validated_pcm
from .common import sha256_file
from .context_decoding import ContextASREngine

DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / (
    "models/asr/models--Systran--faster-whisper-base/snapshots/"
    "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
)
PROMPT_TOKEN_LIMIT = 192
PRECISIONS = {"cpu": ("int8", "float32"), "cuda": ("float16", "int8_float16", "float32")}
AUDIO_FRONTENDS = ("reference", "vectorized", "prefix")


@dataclass(frozen=True)
class DecodeSettings:
    device: str = "cpu"
    precision: str = "int8"
    beam_size: int = 5
    speech_gate: bool = True
    reuse_encoder: bool = False
    reuse_frontend: bool = False
    cpu_threads: int = 4
    audio_frontend: str = "prefix"

    def __post_init__(self) -> None:
        if self.device not in PRECISIONS or self.precision not in PRECISIONS[self.device]:
            raise ValueError("Unsupported Whisper device or compute type")
        if type(self.beam_size) is not int or not 1 <= self.beam_size <= 10:
            raise ValueError("beam_size must be between 1 and 10")
        if type(self.cpu_threads) is not int or not 1 <= self.cpu_threads <= 64:
            raise ValueError("cpu_threads must be between 1 and 64")
        if self.device != "cpu" and self.cpu_threads != 4:
            raise ValueError("CPU thread tuning is only supported for CPU inference")
        if type(self.speech_gate) is not bool:
            raise ValueError("speech_gate must be boolean")
        if self.audio_frontend not in AUDIO_FRONTENDS:
            raise ValueError("Unsupported audio frontend")
        if type(self.reuse_encoder) is not bool:
            raise ValueError("reuse_encoder must be boolean")
        if type(self.reuse_frontend) is not bool or (self.reuse_frontend and not self.reuse_encoder):
            raise ValueError("Frontend reuse requires request-scoped encoder reuse")

    def describe(self) -> dict:
        gate = "silero_prefix_v1" if self.audio_frontend == "prefix" else "silero_whole_clip_v1"
        return {**asdict(self), "temperature": 0.0, "condition_on_previous_text": False,
                "vad_filter": False, "prompt_token_limit": PROMPT_TOKEN_LIMIT,
                "gate": gate if self.speech_gate else "digital_zero_only"}


def snapshot_revision(directory: Path) -> str:
    # Require the tokenizer even when local_files_only is set. A missing tokenizer
    # can otherwise trigger a separate lookup by the underlying tokenizer library.
    files = ["model.bin", "config.json", "tokenizer.json"]
    files += [name for name in ("vocabulary.txt", "vocabulary.json", "preprocessor_config.json")
              if (directory / name).is_file()]
    if len(files) == 3 or not any(name.startswith("vocabulary.") for name in files):
        raise ValueError("Missing local Whisper vocabulary")
    digest = hashlib.sha256()
    for name in files:
        path = directory / name
        if not path.is_file() or not path.resolve().is_relative_to(directory.resolve()):
            raise ValueError(f"Missing or external Whisper file: {name}")
        digest.update(f"{name}:{sha256_file(path)}\n".encode("ascii"))
    return digest.hexdigest()


def read_pcm(path: Path):
    """Use the service's validated PCM contract, avoiding a second media demux."""
    import numpy as np

    return np.frombuffer(read_validated_pcm(path), dtype=np.int16).astype(np.float32) / np.float32(32768)


def _strong_speech_prefix(samples, model: Callable) -> bool:
    """Positive evidence only. Never use a negative prefix to reject a clip."""
    # The pinned Silero wrapper mutates the last 64 samples of its input.
    # Give it a private extra frame and ignore that frame's probability.
    scores = model(samples[:49 * 512].copy())
    if getattr(scores, "shape", None) != (49,):
        return False
    streak = 0
    for score in scores[:-1]:
        streak = streak + 1 if .85 <= score <= 1 else 0
        if streak >= 5:  # 160 ms of sustained activity, beyond the 100 ms gate
            return True
    return False


def has_speech(path: Path, *, probe: bool = False) -> bool:
    """Detect speech without removing any samples from the decoder input."""
    import faster_whisper
    from faster_whisper import vad

    samples = read_pcm(path)
    if probe and len(samples) >= 4 * 16000 and getattr(faster_whisper, "__version__", None) == "1.2.1":
        try:
            if _strong_speech_prefix(samples, vad.get_vad_model()):
                return True
        except (ValueError, RuntimeError):
            pass  # An unavailable fast path must not decide that the clip is silent.
    return bool(vad.get_speech_timestamps(samples, vad.VadOptions(min_speech_duration_ms=100)))


@dataclass
class EncoderStats:
    calls: int = 0
    hits: int = 0
    windows: dict = field(default_factory=dict, repr=False)
    frontend: dict = field(default_factory=dict, repr=False)
    feature_hits: int = 0
    language_hits: int = 0

    def counts(self) -> dict[str, int]:
        return {"encoder_calls": self.calls, "encoder_reuses": self.hits,
                "feature_reuses": self.feature_hits, "language_reuses": self.language_hits}


class RequestEncoder:
    """Reuse only identical Mel inputs inside one synchronous transcription.

    The detector and segment generator can see different final frames. Neither
    a path nor the segment index alone identifies an encoder input. Keep at most
    two windows, compare the full bytes, and discard them even on cancellation.
    """
    def __init__(self, enabled: bool):
        self.enabled = enabled
        self._state: ContextVar[EncoderStats | None] = ContextVar("whisper_request", default=None)

    @contextmanager
    def scope(self) -> Iterator[EncoderStats]:
        state = EncoderStats()
        token = self._state.set(state)
        try:
            yield state
        finally:
            state.windows.clear()
            state.frontend.clear()
            self._state.reset(token)

    def transform(self, kind: str, data: Any, compute: Callable) -> Any:
        """Memoize one default transform of each kind. Returns a private copy."""
        state = self._state.get()
        if state is None or not self.enabled or not 0 < data.nbytes <= 2 * 1024 * 1024:
            return compute()
        if kind not in ("features", "language"):
            raise ValueError("Unknown frontend transform")
        key = (data.shape, data.dtype.str, data.tobytes(order="C"))
        existing = state.frontend.get(kind)
        if existing is not None and existing[0] == key:
            if kind == "features":
                state.feature_hits += 1
            else:
                state.language_hits += 1
            return copy.deepcopy(existing[1])
        result = compute()
        state.frontend[kind] = (key, copy.deepcopy(result))
        return result

    def encode(self, features: Any, compute: Callable) -> Any:
        state = self._state.get()
        if state is None:
            return compute(features)
        key = None
        if self.enabled and 0 < features.nbytes <= 2 * 1024 * 1024:
            key = (features.shape, features.dtype.str, features.tobytes(order="C"))
            if key in state.windows:
                state.hits += 1
                return state.windows[key]
        state.calls += 1
        encoded = compute(features)
        if key is not None and len(state.windows) < 2:
            state.windows[key] = encoded
        return encoded


class ScopedFeatures:
    def __init__(self, extractor: Any, encoder: RequestEncoder):
        self.extractor, self.encoder = extractor, encoder

    def __getattr__(self, name):
        return getattr(self.extractor, name)

    def __call__(self, waveform, *args, **kwargs):
        if args or kwargs not in ({}, {"chunk_length": None}):
            return self.extractor(waveform, *args, **kwargs)
        return self.encoder.transform("features", waveform, lambda: self.extractor(waveform, **kwargs))


class FasterWhisperDecoder:
    model_id = "faster-whisper"

    def __init__(self, model: Any, revision: str, settings: DecodeSettings,
                 encoder: RequestEncoder | None = None):
        self.model, self.revision, self.settings = model, revision, settings
        self.encoder = encoder or RequestEncoder(settings.reuse_encoder)

    def decode(self, path: Path, *, language: str | None = None,
               hotwords: tuple[str, ...] = (), prompt: str = "") -> dict[str, str]:
        if hotwords or language not in (None, "zh", "en"):
            raise ValueError("Expected a Whisper prompt and auto, zh or en language")
        if prompt:
            # Match the leading space used by faster-whisper for initial_prompt.
            ids = self.model.hf_tokenizer.encode(" " + prompt.strip(), add_special_tokens=False).ids
            if len(ids) > PROMPT_TOKEN_LIMIT:
                raise ValueError("Whisper prompt token budget exceeded")
        segments, info = self.model.transcribe(
            read_pcm(path), language=language, initial_prompt=prompt or None,
            beam_size=self.settings.beam_size, temperature=0.0,
            condition_on_previous_text=False, vad_filter=False,
        )
        # Iteration performs inference. Consume the generator inside the timed call.
        text = " ".join(part.text.strip() for part in segments if part.text.strip())
        return {"text": text, "raw_text": text, "language": info.language}


def load_decoder(directory: Path, settings: DecodeSettings) -> FasterWhisperDecoder:
    directory = directory.resolve()
    revision = snapshot_revision(directory)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import ctranslate2
    from faster_whisper import WhisperModel

    if settings.device == "cuda" and not ctranslate2.get_cuda_device_count():
        raise RuntimeError("CUDA unavailable. Use the CPU launcher or check NVIDIA drivers.")
    if settings.precision not in ctranslate2.get_supported_compute_types(settings.device):
        raise RuntimeError("Requested compute type is unavailable on this device")
    encoder = RequestEncoder(settings.reuse_encoder)

    class ScopedWhisperModel(WhisperModel):
        def encode(self, features):
            return encoder.encode(features, super().encode)

        def detect_language(self, *args, **kwargs):
            detect = super().detect_language
            if (settings.reuse_frontend and not args and kwargs.get("features") is not None
                    and set(kwargs) == {"features", "language_detection_segments", "language_detection_threshold"}
                    and kwargs["language_detection_segments"] == 1 and kwargs["language_detection_threshold"] == .5):
                return encoder.transform("language", kwargs["features"], lambda: detect(**kwargs))
            return detect(*args, **kwargs)

    model = ScopedWhisperModel(str(directory), device=settings.device, compute_type=settings.precision,
                               cpu_threads=settings.cpu_threads, num_workers=1, local_files_only=True)
    if settings.reuse_frontend:
        model.feature_extractor = ScopedFeatures(model.feature_extractor, encoder)
    return FasterWhisperDecoder(model, revision, settings, encoder)


class LocalWhisperEngine(ContextASREngine):
    decoder: FasterWhisperDecoder

    def transcribe(self, **kwargs) -> dict:
        with self.decoder.encoder.scope() as stats:
            result = super().transcribe(**kwargs)
            result.update(stats.counts())
            return result


def make_engine(runtime: Path, decoder: FasterWhisperDecoder) -> ContextASREngine:
    frontend = decoder.settings.audio_frontend
    return LocalWhisperEngine(runtime, decoder, mode="whisper_prompt",
                              wav_inspector=partial(inspect_wav, vectorized=frontend != "reference"),
                              speech_gate=partial(has_speech, probe=frontend == "prefix")
                              if decoder.settings.speech_gate else None)
