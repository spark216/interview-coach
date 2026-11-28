"""Run the same upload client against fixture or real offline models."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import threading
import wave
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_router import ASRRouter
from interview_data_factory.asr_service import MAX_WAV_BYTES, create_server
from interview_data_factory.asr_workers import (
    DEFAULT_MODEL, SENSEVOICE_MODEL, LocalFunASRAdapter, ModelSpec,
    check_gpu, device_lease, validate_server_environment,
)
from interview_data_factory.common import ensure_local_path, read_jsonl

SENSE, PARA = "sensevoice", "paraformer_hotword10"  # Stable compatibility key.
CASES = (
    ("en-first", "en", SENSE, "video_10a4321970ba61fc_srt_000015"),
    ("zh", "zh", PARA, "video_10a4321970ba61fc_srt_000100"),
    ("mixed", "mixed", PARA, "video_10a4321970ba61fc_srt_000203"),
    ("en-again", "en", SENSE, "video_39e4746e4fb80fe9_srt_000020"),
)
FIXTURES = (("The model processes audio", None), ("这是中文语音示例", "这是中文语音示例"),
            ("这是 Transformer 音频模型", "这是 Transformer 音频模型"), ("The language changes again", None))


def upload(port: int, audio: bytes, *, segment_id: str) -> tuple[int, dict]:
    if not 0 < len(audio) <= MAX_WAV_BYTES:
        raise ValueError("Expected a nonempty WAV body of at most 1 MiB")
    request_id = uuid4().hex
    query = urlencode({"segment_id": segment_id, "request_id": request_id})
    with_connection = HTTPConnection("127.0.0.1", port, timeout=360)
    try:
        with_connection.request("POST", "/v1/transcribe/wav?" + query, audio,
                                {"Content-Type": "audio/wav", "Content-Length": str(len(audio))})
        response = with_connection.getresponse()
        payload = json.loads(response.read())
        if response.status == 200 and (payload.get("request_id") != request_id or payload.get("segment_id") != segment_id):
            raise RuntimeError("ASR response did not match request identifiers")
        return response.status, payload
    finally:
        with_connection.close()


def pcm(sample: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(sample.to_bytes(2, "little", signed=True) * 16000)
    return buffer.getvalue()


class FixtureWorker:
    process = None

    def __init__(self, route):
        self.route = route

    def predict(self, path):
        with wave.open(str(path), "rb") as wav:
            i = int.from_bytes(wav.readframes(1), "little", signed=True) - 1000
        sense, para = FIXTURES[i]
        if self.route == PARA and para is None:
            raise AssertionError("Unexpected Paraformer invocation for English")
        text = sense if self.route == SENSE else para
        tag = "en" if para is None else "zh"
        return {"text": text, "raw_text": f"<|{tag}|>{text}" if self.route == SENSE else text,
                "model_id": f"fixture/{self.route}", "model_revision": "fixture",
                "confidence": None, "decoding_config": {"hotword_mode": "terms_only" if self.route == PARA else "disabled"}}

    def close(self):
        pass


class DemoWorker:
    """Adapter lifetime is the lifetime of this temporary service process."""
    def __init__(self, adapter):
        self.adapter = adapter

    @property
    def process(self):
        return self.adapter.model

    def predict(self, path):
        return self.adapter.predict(path)

    def close(self):
        self.adapter.model = None


@contextmanager
def listening(router):
    server = create_server(router, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        router.close()


def scripted_demo(port, audio_for, mode, show_text=False):
    checks = []
    for i, (name, language, route, key) in enumerate(CASES):
        code, prediction = upload(port, audio_for(i, key), segment_id=name)
        text = prediction.get("text") or ""
        has_han = bool(re.search(r"[\u3400-\u9fff]", text))
        has_latin = bool(re.search(r"[A-Za-z]", text))
        script_ok = {"en": has_latin and not has_han, "zh": has_han,
                     "mixed": has_han and has_latin}[language]
        passed = (code == 200 and prediction.get("status") == "ok" and script_ok
                  and prediction.get("language_guess") == language and prediction.get("route") == route
                  and not prediction.get("debug") and prediction.get("language_hint") is None
                  and (route != PARA or prediction.get("decoding_config", {}).get("hotword_mode") == "terms_only"))
        row = {"case": name, "http": code, "language": prediction.get("language_guess"),
               "route": prediction.get("route"), "needs_review": prediction.get("needs_review"),
               "both_scripts": has_han and has_latin, "pass": passed}
        if show_text:
            row["text"] = text
        checks.append(row)
    code, silence = upload(port, pcm(0), segment_id="silence")
    checks.append({"case": "silence", "http": code, "pass": code == 200 and silence.get("status") == "silence"
                   and silence.get("text") == "" and silence.get("route") == "none"})
    result = {"mode": mode, "passed": all(row["pass"] for row in checks), "cases": checks}
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return result["passed"]


def existing_dev_audio():
    data = ROOT / "data"
    rows = read_jsonl(data / "manifests/gold_dev_v1.jsonl")
    if len(rows) != 23 or any(r["split"] != "dev" or not r["text_validated"] for r in rows):
        raise ValueError("Expected the fixed dev dataset")
    clips = {row["segment_id"]: ensure_local_path(data, row["clip_path"]) for row in rows}
    if any(key not in clips or not clips[key].is_file() for _, _, _, key in CASES):
        raise FileNotFoundError("Selected dev clips unavailable")
    return lambda _, key: clips[key].read_bytes()


def real_single_gpu_demo(gpu_index, show_text):
    validate_server_environment(ROOT)
    paths = list((ROOT / "models").rglob("model.pt"))
    data = ROOT / "data"
    output = data / ".runtime" / "asr_api_demo" / uuid4().hex
    output.mkdir(parents=True, exist_ok=False)
    load_audio = existing_dev_audio()
    gpu = check_gpu(gpu_index, output / "gpu_preflight.jsonl", 5, 2, 0.50)
    os.environ["CUDA_VISIBLE_DEVICES"] = gpu["gpu_uuid"]
    with device_lease(ROOT / ".runtime" / "asr_router" / (gpu["gpu_uuid"] + ".lock")):
        workers = {}
        for route, model in ((SENSE, SENSEVOICE_MODEL), (PARA, DEFAULT_MODEL)):
            matches = [p.parent for p in paths if p.parent.name == model.split("/")[-1] or model.replace("/", "--") in p.parts]
            if len(matches) != 1:
                raise ValueError("Expected a unique local model snapshot")
            workers[route] = DemoWorker(LocalFunASRAdapter(ROOT, ModelSpec(
                route, model, str(matches[0].relative_to(ROOT)), gpu["gpu_uuid"],
                "terms_only" if route == PARA else None)))
        # Lifetime of these adapters is the lifetime of this demo process.
        router = ASRRouter(data, workers, output / "trace.jsonl")
        print(json.dumps({"gpu_index": gpu["gpu_index"], "preflight_log": str(output.relative_to(ROOT) / "gpu_preflight.jsonl")}))
        with listening(router) as port:
            return scripted_demo(port, load_audio, "real_gpu_dev_examples", show_text)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--fixtures", action="store_true", help="Exercise HTTP and routing without model weights")
    group.add_argument("--dev-port", type=int, help="Call an already-running local service with the fixed dev examples")
    group.add_argument("--gpu-demo", choices=("4", "5"), help="Start a temporary single-GPU local service with real models")
    group.add_argument("--wav", type=Path, help="Call the local service with your own preprocessed WAV")
    cli.add_argument("--port", type=int, default=8766, help="Service port for --wav")
    cli.add_argument("--show-text", action="store_true", help="Print local transcripts for dev examples")
    args = cli.parse_args()
    if args.fixtures:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            router = ASRRouter(root, {route: FixtureWorker(route) for route in (SENSE, PARA)}, root / "trace.jsonl")
            with listening(router) as port:
                ok = scripted_demo(port, lambda i, _: pcm(1000 + i), "fixtures_not_model_inference", True)
    elif args.dev_port is not None:
        ok = scripted_demo(args.dev_port, existing_dev_audio(), "real_dev_examples", args.show_text)
    elif args.gpu_demo:
        ok = real_single_gpu_demo(args.gpu_demo, args.show_text)
    else:
        with args.wav.open("rb") as wav:
            code, result = upload(args.port, wav.read(MAX_WAV_BYTES + 1), segment_id="manual-demo")
        print(json.dumps({"http": code, **result}, ensure_ascii=False))
        ok = code == 200
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
