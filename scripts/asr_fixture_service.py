"""Loopback-only ASR contract fixture. This is NOT model inference."""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_router import ASRRouter
from interview_data_factory.asr_service import create_server


class BrowserFixtureWorker:
    process = None

    def __init__(self, route: str):
        self.route = route

    def predict(self, path: Path) -> dict:
        text = "这是 Transformer 音频模型"
        return {
            "text": text,
            "raw_text": f"<|zh|>{text}" if self.route == "sensevoice" else text,
            "model_id": f"fixture/{self.route}",
            "model_revision": "fixture-not-model-inference",
            "confidence": None,
            "decoding_config": {"hotword_mode": "terms_only"},
        }

    def close(self) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--runtime-dir", type=Path, default=ROOT / ".runtime" / "asr_browser_fixture")
    args = parser.parse_args()
    data_root = args.runtime_dir.resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    router = ASRRouter(data_root, {
        "sensevoice": BrowserFixtureWorker("sensevoice"),
        "paraformer_hotword10": BrowserFixtureWorker("paraformer_hotword10"),
    }, data_root / f"trace-{uuid.uuid4().hex}.jsonl")
    server = create_server(router, args.port, engine_version="fixture-v1", allow_path_requests=False)
    print(f"FIXTURE ONLY — not model inference. ASR contract server on 127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        router.close()


if __name__ == "__main__":
    main()
