"""Serve a local faster-whisper snapshot on CPU and loopback."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
for source in (ROOT / "src", ROOT / ".venv"):
    sys.path.insert(0, str(source))

from interview_data_factory.asr_router import POLICY, inspect_wav
from interview_data_factory.asr_service import create_server
from interview_data_factory.common import ensure_local_path


DEFAULT_MODEL_DIR = ROOT / (
    "models/asr/models--Systran--faster-whisper-base/snapshots/"
    "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
)


class WhisperEngine:
    def __init__(self, runtime_dir: Path, model: Any):
        self.root = runtime_dir.resolve()
        self.model = model
        self.process = model
        self.workers = {"faster_whisper": self}

    def transcribe(
        self, *, audio_path: Path, segment_id: str, request_id: str | None = None,
        start_ms: int = 0, end_ms: int | None = None,
    ) -> dict[str, Any]:
        path = ensure_local_path(self.root / ".runtime/asr_uploads", audio_path)
        audio = inspect_wav(path)
        actual_end = start_ms + round(audio["duration_s"] * 1000)
        if end_ms is not None and (end_ms <= start_ms or abs(end_ms - actual_end) > 100):
            raise ValueError("end_ms disagrees with clip duration")
        result = {
            "segment_id": segment_id, "request_id": request_id or uuid4().hex,
            "start_ms": start_ms, "end_ms": actual_end if end_ms is None else end_ms,
            "status": "silence", "text": "", "language_guess": "unknown",
            "route": "none", "needs_review": False,
        }
        if audio["rms"] <= POLICY["silence_rms"]:
            return result
        try:
            segments, info = self.model.transcribe(
                str(path), beam_size=5, temperature=0.0, condition_on_previous_text=False, vad_filter=False,
            )
            text = " ".join(part.text.strip() for part in segments if part.text.strip())
        except (RuntimeError, ValueError, OSError):
            return {**result, "status": "failed", "needs_review": True}
        if not text:
            return {**result, "status": "failed", "needs_review": True}
        return {
            **result, "status": "ok", "text": text, "language_guess": info.language,
            "route": "faster_whisper_cpu", "needs_review": True,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=os.environ.get("RETEST_WHISPER_MODEL_DIR") or DEFAULT_MODEL_DIR)
    args = parser.parse_args()
    if not (args.model_dir / "model.bin").is_file():
        parser.error("Missing local Whisper weights. Set RETEST_WHISPER_MODEL_DIR to the verified snapshot directory.")

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        parser.error(f"Install the CPU ASR dependency in this Python environment: {exc}")

    model = WhisperModel(
        str(args.model_dir.resolve()), device="cpu", compute_type="int8",
        cpu_threads=4, num_workers=1, local_files_only=True,
    )
    engine = WhisperEngine(args.runtime_dir, model)
    with create_server(
        engine, args.port, engine_version="faster-whisper-cpu-v1", allow_path_requests=False,
    ) as server:
        print(f"Local faster-whisper CPU INT8 ready on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
