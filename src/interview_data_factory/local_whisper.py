"""Offline faster-whisper adapter for the shared context engine and paired runner.

Model libraries are optional. Importing this module does not initialize CUDA.
"""
from __future__ import annotations

import hashlib
import os
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .common import sha256_file
from .context_decoding import ContextASREngine

DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / (
    "models/asr/models--Systran--faster-whisper-base/snapshots/"
    "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
)
PROMPT_TOKEN_LIMIT = 192
PRECISIONS = {"cpu": ("int8", "float32"), "cuda": ("float16", "int8_float16", "float32")}


@dataclass(frozen=True)
class DecodeSettings:
    device: str = "cpu"
    precision: str = "int8"
    beam_size: int = 5
    speech_gate: bool = True

    def __post_init__(self) -> None:
        if self.device not in PRECISIONS or self.precision not in PRECISIONS[self.device]:
            raise ValueError("Unsupported Whisper device or compute type")
        if type(self.beam_size) is not int or not 1 <= self.beam_size <= 10:
            raise ValueError("beam_size must be between 1 and 10")
        if type(self.speech_gate) is not bool:
            raise ValueError("speech_gate must be boolean")

    def describe(self) -> dict:
        return {**asdict(self), "temperature": 0.0, "condition_on_previous_text": False,
                "vad_filter": False, "prompt_token_limit": PROMPT_TOKEN_LIMIT,
                "gate": "silero_whole_clip_v1" if self.speech_gate else "digital_zero_only"}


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

    with wave.open(str(path), "rb") as source:
        frames = source.getnframes()
        if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype()) != (1, 2, 16000, "NONE"):
            raise ValueError("Expected 16 kHz mono PCM16 WAV")
        if not 0 < frames <= 30 * 16000:
            raise ValueError("Audio must be a nonempty segment of at most 30 seconds")
        raw = source.readframes(frames)
        if len(raw) != frames * 2:
            raise ValueError("Truncated PCM16 payload")
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / np.float32(32768)


def has_speech(path: Path) -> bool:
    """Reject non-speech without deleting pauses, first words or weak syllables."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    samples = read_pcm(path)
    return bool(get_speech_timestamps(samples, VadOptions(min_speech_duration_ms=100)))


class FasterWhisperDecoder:
    model_id = "faster-whisper"

    def __init__(self, model: Any, revision: str, settings: DecodeSettings):
        self.model, self.revision, self.settings = model, revision, settings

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
    model = WhisperModel(str(directory), device=settings.device, compute_type=settings.precision,
                         cpu_threads=4, num_workers=1, local_files_only=True)
    return FasterWhisperDecoder(model, revision, settings)


def make_engine(runtime: Path, decoder: FasterWhisperDecoder) -> ContextASREngine:
    return ContextASREngine(runtime, decoder, mode="whisper_prompt",
                            speech_gate=has_speech if decoder.settings.speech_gate else None)
