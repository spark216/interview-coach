"""Serve the local SenseVoice INT8 model on loopback. Never download weights."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_service import create_server
from interview_data_factory.local_sensevoice import DEFAULT_MODEL_DIR, ENGINE_VERSION, load_decoder, make_engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--runtime-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=os.environ.get("RETEST_SENSEVOICE_MODEL_DIR") or DEFAULT_MODEL_DIR)
    parser.add_argument("--max-waiting", type=int, choices=range(9), default=3)
    args = parser.parse_args()
    try:
        engine = make_engine(args.runtime_dir, load_decoder(args.model_dir))
    except (ImportError, ValueError, RuntimeError, OSError) as exc:
        parser.error(f"Cannot start SenseVoice. Check the offline model and sherpa-onnx installation: {exc}")
    with create_server(engine, args.port, engine_version=ENGINE_VERSION, allow_path_requests=False,
                       supports_context=False, max_waiting=args.max_waiting) as server:
        print(f"{ENGINE_VERSION} ready on 127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
