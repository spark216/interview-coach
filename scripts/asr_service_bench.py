"""Measure loopback status availability under paired synthetic Whisper traffic."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_context_transport import context_wire_hash, encode_context_header
from interview_data_factory.asr_dispatch import QUEUE_TIMEOUT_HEADER, QueueFull
from interview_data_factory.asr_service import create_server
from interview_data_factory.local_whisper import DEFAULT_MODEL_DIR, PRECISIONS, DecodeSettings, load_decoder, make_engine
from scripts.asr_whisper_eval import load_jobs, wire
from services.api.model_adapters import LocalHTTPASRAdapter


def samples(prepared: Path, bound: Path) -> list[tuple[bytes, dict]]:
    jobs = [j for j in load_jobs(prepared, bound) if j[0]["arm"] == "grounded" and j[0]["hotwords"]
            and j[1]["variant"] == "original_tts" and j[1]["audio_source"] == "preinstalled_sapi"]
    jobs.sort(key=lambda job: (-job[1]["duration_s"], job[0]["case_id"]))
    if len(jobs) < 4:
        raise ValueError("Need four clean synthetic speech requests with context")
    selected = []
    for request, audio, path in jobs[:4]:
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != audio["audio_sha256"]:
            raise ValueError("Synthetic WAV changed")
        selected.append((blob, wire(request)))
    return selected


class ObservedEngine:
    """Arm one probe on the first model entry, independently of HTTP ordering."""

    def __init__(self, engine):
        self.root, self.workers, self.engine = engine.root, engine.workers, engine
        self.entered, self.finished = threading.Event(), threading.Event()
        self.calls = []

    def transcribe(self, **kwargs):
        self.calls.append(kwargs["request_id"])
        self.entered.set()
        try:
            return self.engine.transcribe(**kwargs)
        finally:
            self.finished.set()


@contextmanager
def listening(engine: ObservedEngine, max_waiting: int | None):
    with create_server(engine, 0, supports_context=True, allow_path_requests=False,
                       max_waiting=max_waiting) as server:
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def send(port, clip, index, barrier=None, *, timeout=120, queue_ms=None):
    wav, context = clip
    identifier = f"synthetic-{index}"
    path = f"/v1/transcribe/wav?segment_id={identifier}&request_id={identifier}"
    headers = {"Content-Type": "audio/wav", "X-ASR-Context": encode_context_header(context)}
    if queue_ms is not None:
        headers[QUEUE_TIMEOUT_HEADER] = str(queue_ms)
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    if barrier:
        barrier.wait(timeout=10)
    started = time.perf_counter()
    try:
        conn.request("POST", path, wav, headers)
        response = conn.getresponse()
        body = response.read(2 * 1024 * 1024 + 1)
        elapsed = (time.perf_counter() - started) * 1000
        if response.status == 429 and json.loads(body) == {"error": "asr_busy"}:
            raise QueueFull
        if response.status == 504 and json.loads(body) == {"error": "asr_queue_timeout"}:
            raise TimeoutError
        if response.status != 200 or len(body) > 2 * 1024 * 1024:
            raise RuntimeError("Expected successful transcription")
        data = json.loads(body)
        if (data.get("status") != "ok" or not data.get("text", "").strip()
                or data.get("segment_id") != identifier or data.get("request_id") != identifier
                or data.get("context_wire_hash") != context_wire_hash(context)
                or data.get("context_decode_performed") is not True):
            raise RuntimeError("Synthetic request was not decoded as expected")
        timing = response.getheader("Server-Timing")
        stages = {}
        if timing is not None:
            match = re.fullmatch(r"queue;dur=(\d+\.\d+), decode;dur=(\d+\.\d+)", timing)
            if not match:
                raise ValueError("Invalid timing fields")
            stages = {"queue_ms": float(match[1]), "decode_ms": float(match[2])}
        return (data["text"], data["status"], data["context_decision"]), {"http_ms": elapsed, **stages}
    finally:
        conn.close()


def burst(port, engine, clips, clients):
    probe = LocalHTTPASRAdapter(f"http://127.0.0.1:{port}", engine.root)
    engine.entered.clear()
    engine.finished.clear()
    gate = threading.Barrier(len(clips))
    requests = [clients.submit(send, port, clip, index, gate) for index, clip in enumerate(clips)]
    if not engine.entered.wait(10):
        raise RuntimeError("Inference did not start")
    # Give the other clients time to submit while the first model call is busy.
    time.sleep(.035)
    if engine.finished.is_set():
        raise RuntimeError("The first request ended before the scheduled status probe")
    started = time.perf_counter()
    status = probe.probe()  # the actual application health probe, 1 s timeout
    elapsed = (time.perf_counter() - started) * 1000
    results = [task.result() for task in requests]
    return ([item[0] for item in results],
            {"ready": status["ready"], "probe_ms": elapsed, "timings": [item[1] for item in results]})


def summarize(rows: list[dict], queued: bool) -> dict:
    def quantiles(values):
        distribution = sorted(values)
        if not distribution or any(not math.isfinite(n) or n < 0 for n in distribution):
            raise ValueError("Invalid timing sample")
        return {f"p{p}": round(distribution[math.ceil(len(distribution) * p / 100) - 1], 2)
                for p in (50, 95)}

    data = [duration for row in rows for duration in row["timings"]]
    fields = {"http_ms", "queue_ms", "decode_ms"} if queued else {"http_ms"}
    if any(set(duration) != fields for duration in data):
        raise ValueError("The server did not return the expected timing metrics")
    return {"probes": len(rows), "ready": sum(row["ready"] for row in rows), "requests": len(data),
            "probe_ms": quantiles(row["probe_ms"] for row in rows),
            **{field: quantiles(d[field] for d in data) for field in sorted(fields)}}


def benchmark(engine, clips, rounds: int) -> dict:
    monitor = ObservedEngine(engine)
    groups = {size: {"serial": [], "bounded": []} for size in (1, 2, 4)}
    matches = 0
    with listening(monitor, None) as serial, listening(monitor, 3) as bounded, ThreadPoolExecutor(4) as clients:
        ports = {"serial": serial, "bounded": bounded}
        # One loaded model. No simultaneous bursts across the two listeners.
        first, cold = send(serial, clips[0], 0)
        if send(bounded, clips[0], 0)[0] != first:
            raise RuntimeError("Warm-up outputs differed")
        for trial in range(rounds):
            for size, modes in groups.items():
                order = ("serial", "bounded") if trial % 2 == 0 else ("bounded", "serial")
                paired = {}
                for name in order:
                    paired[name], row = burst(ports[name], monitor, clips[:size], clients)
                    modes[name].append(row)
                if paired["serial"] != paired["bounded"]:
                    raise RuntimeError("Different response text, status or selection")
                matches += size
    return {"first_http_ms": round(cold["http_ms"], 2), "paired_requests": matches,
            "results": {str(size): {key: summarize(rows, key == "bounded") for key, rows in modes.items()}
                        for size, modes in groups.items()}}


def expiry_benchmark(engine, clips, rounds):
    """Compare the same bounded server with and without the waiting budget."""
    monitor = ObservedEngine(engine)
    results = {key: {"expired_decodes": 0, "fresh_success": 0} for key in ("no_budget", "budget")}
    with listening(monitor, 1) as port, ThreadPoolExecutor(1) as clients:
        adapter = LocalHTTPASRAdapter(f"http://127.0.0.1:{port}", engine.root)
        references = {i: send(port, clips[i], i)[0] for i in (0, 2)}
        for trial in range(rounds):
            for mode in (("no_budget", "budget") if trial % 2 == 0 else ("budget", "no_budget")):
                monitor.entered.clear()
                monitor.finished.clear()
                monitor.calls.clear()
                first = clients.submit(send, port, clips[0], 0)
                if not monitor.entered.wait(10):
                    raise RuntimeError("First decode did not start")
                try:
                    send(port, clips[1], 1, timeout=.12, queue_ms=120 if mode == "budget" else None)
                except TimeoutError:
                    pass
                else:
                    raise RuntimeError("Expected a timeout. Use a longer first clip or a slower decoder.")
                time.sleep(.08)
                queue = adapter.probe().get("queue", {})
                if monitor.finished.is_set() or queue.get("waiting") != int(mode == "no_budget"):
                    raise RuntimeError("Expected a busy model and a known waiting slot before the third request")
                try:
                    fresh = send(port, clips[2], 2)[0]
                except QueueFull:
                    fresh = None
                if first.result()[0] != references[0] or (fresh is not None and fresh != references[2]):
                    raise RuntimeError("Transcription, status or selection changed")
                # A disconnected client can leave a model call behind in the control arm.
                until = time.monotonic() + 120
                while adapter.probe()["queue"]["active"]:
                    if time.monotonic() >= until:
                        raise RuntimeError("Model did not drain")
                    time.sleep(.05)
                stale = monitor.calls.count("synthetic-1")
                if (stale, fresh is not None) != (int(mode == "no_budget"), mode == "budget"):
                    raise RuntimeError("Unexpected model calls after timeout")
                results[mode]["expired_decodes"] += stale
                results[mode]["fresh_success"] += int(fresh is not None)
        queue = adapter.probe()["queue"]
        if queue["expired"] != rounds or queue["rejected"] != rounds:
            raise RuntimeError("Queue counters disagree with observed requests")
    return {"max_waiting": 1, "client_timeout_ms": 120, "after_timeout_ms": 80, "results": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--bound", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=os.environ.get("RETEST_WHISPER_MODEL_DIR") or DEFAULT_MODEL_DIR)
    parser.add_argument("--device", choices=PRECISIONS, default="cpu")
    parser.add_argument("--cpu-threads", type=int, default=4, help="CPU threads per decoder")
    parser.add_argument("--rounds", type=int, choices=range(1, 21), default=4)
    parser.add_argument("--queue-expiry", action="store_true", help="Replay a timeout while one decode is running")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new aggregate report path")
    clips = samples(args.prepared, args.bound)
    cuda = args.device == "cuda"
    settings = DecodeSettings(args.device, PRECISIONS[args.device][0], 5, True, cuda, cuda,
                              cpu_threads=args.cpu_threads)
    started = time.perf_counter()
    decoder = load_decoder(args.model_dir, settings)
    load_ms = round((time.perf_counter() - started) * 1000, 2)
    with tempfile.TemporaryDirectory(prefix="asr-http-") as folder:
        run = expiry_benchmark if args.queue_expiry else benchmark
        metrics = run(make_engine(Path(folder), decoder), clips, args.rounds)
    workload = "synthetic-queue-expiry-v1" if args.queue_expiry else "synthetic-loopback-v1"
    report = {"workload": workload, "rounds": args.rounds,
              "settings": settings.describe(), "model_revision": decoder.revision,
              "load_ms": load_ms, "probe_timeout_ms": 1000, **metrics}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
