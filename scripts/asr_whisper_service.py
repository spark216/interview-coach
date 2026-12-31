"""Serve one offline faster-whisper model on loopback with optional context."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_service import create_server
from interview_data_factory.local_whisper import (
    AUDIO_FRONTENDS, DEFAULT_MODEL_DIR, PRECISIONS, DecodeSettings, load_decoder, make_engine,
)


def cpu_threads(device: str, override: int | None) -> int:
    if override is not None:
        return override
    if device == "cpu":
        try:
            return int(os.environ.get("RETEST_WHISPER_CPU_THREADS") or "4")
        except ValueError:
            raise ValueError("RETEST_WHISPER_CPU_THREADS must be an integer") from None
    return 4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8769)
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=os.environ.get("RETEST_WHISPER_MODEL_DIR") or DEFAULT_MODEL_DIR)
    parser.add_argument("--device", choices=PRECISIONS, default="cpu")
    parser.add_argument("--precision", help="Defaults to int8 on CPU and float16 on CUDA")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--cpu-threads", type=int, help="CPU threads per decoder, overrides RETEST_WHISPER_CPU_THREADS")
    parser.add_argument("--reuse", choices=("none", "encoder", "frontend"),
                        default=os.environ.get("RETEST_WHISPER_REUSE"),
                        help="Scope repeated acoustic work to one request")
    parser.add_argument("--max-waiting", type=int, choices=range(9), default=3,
                        help="Waiting audio requests beyond the single running model call")
    parser.add_argument("--serial-http", action="store_true", help="Also serialize health checks for comparison")
    parser.add_argument("--no-speech-gate", action="store_true", help="Only skip digitally silent WAVs")
    parser.add_argument("--audio-frontend", choices=AUDIO_FRONTENDS,
                        default=os.environ.get("RETEST_WHISPER_AUDIO_FRONTEND") or "prefix",
                        help="PCM inspection and speech detection strategy")
    args = parser.parse_args()
    try:
        mode = args.reuse or ("frontend" if args.device == "cuda" else "none")
        if mode not in {"none", "encoder", "frontend"}:
            raise ValueError("Invalid RETEST_WHISPER_REUSE mode")
        settings = DecodeSettings(args.device, args.precision or PRECISIONS[args.device][0],
                                  args.beam_size, not args.no_speech_gate, mode != "none", mode == "frontend",
                                  cpu_threads=cpu_threads(args.device, args.cpu_threads),
                                  audio_frontend=args.audio_frontend)
        decoder = load_decoder(args.model_dir, settings)
    except (ImportError, ValueError, RuntimeError, OSError) as exc:
        parser.error(f"Cannot start local Whisper. Check the offline snapshot, ASR dependencies and device: {exc}")
    engine = make_engine(args.runtime_dir, decoder)
    version = f"faster-whisper-{settings.device}-{settings.precision}-context-v3"
    with create_server(engine, args.port, engine_version=version, supports_context=True,
                       allow_path_requests=False, max_waiting=None if args.serial_http else args.max_waiting) as server:
        detail = f" (cpu_threads={settings.cpu_threads})" if settings.device == "cpu" else ""
        print(f"{version} ready on 127.0.0.1:{server.server_port}{detail}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
