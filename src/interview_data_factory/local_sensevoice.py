"""Offline SenseVoice Small with the same PCM and speech gate as local Whisper."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import sha256_file
from .context_decoding import ContextASREngine
from .local_whisper import has_speech, read_pcm

ENGINE_VERSION = "sensevoice-small-cpu-int8-v1"
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / (
    "models/asr/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
)
# The July 2024 multilingual INT8 export. A different export needs a new evaluation.
MODEL_SHA256 = "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"
VOCABULARY_SHA256 = "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"
FILES = {"model.int8.onnx": MODEL_SHA256, "tokens.txt": VOCABULARY_SHA256}


class SenseVoiceDecoder:
    model_id = "sensevoice-small"
    revision = MODEL_SHA256

    def __init__(self, recognizer: Any):
        self.model = recognizer

    def decode(self, path: Path, *, language: str | None = None,
               hotwords: tuple[str, ...] = (), prompt: str = "") -> dict[str, str]:
        if language is not None or hotwords or prompt:
            raise ValueError("SenseVoice expects automatic language detection without prompts")
        audio = read_pcm(path)
        stream = self.model.create_stream()
        stream.accept_waveform(16000, audio)
        self.model.decode_stream(stream)
        result = stream.result
        lang = str(getattr(result, "lang", "")).strip("<|>")
        return {"text": result.text, "raw_text": result.text,
                "language": lang if lang in {"zh", "en", "ja", "ko", "yue"} else "unknown"}


def load_decoder(directory: Path) -> SenseVoiceDecoder:
    directory = directory.resolve()
    for name, digest in FILES.items():
        path = directory / name
        if not path.is_file() or path.resolve().parent != directory or sha256_file(path) != digest:
            raise ValueError(f"Missing or incompatible SenseVoice file: {name}")
    import sherpa_onnx

    return SenseVoiceDecoder(sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(directory / "model.int8.onnx"), tokens=str(directory / "tokens.txt"),
        num_threads=3, language="auto", use_itn=True, provider="cpu",
    ))


def make_engine(runtime: Path, decoder: SenseVoiceDecoder) -> ContextASREngine:
    return ContextASREngine(runtime, decoder, mode="plain", speech_gate=has_speech)
