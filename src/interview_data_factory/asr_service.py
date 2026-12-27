"""Loopback-only JSON API. Run one service instance, never a prefork GPU web pool."""
from __future__ import annotations

import argparse
import json
import math
import tempfile
import time
import wave
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Lock
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

from .asr_dispatch import MAX_QUEUE_TIMEOUT_MS, QUEUE_TIMEOUT_HEADER, BoundedASRServer, QueueExpired, QueueFull
from .asr_router import ASRRouter, ROUTER_VERSION
from .asr_workers import build_workers
from .common import ensure_local_path, read_jsonl, write_jsonl


MAX_WAV_BYTES = 1024 * 1024  # 30 s * 16000 * 2 plus WAV headers.


class ASREngine(Protocol):
    root: Path
    workers: dict[str, Any]

    def transcribe(self, *, audio_path: Any, **metadata: Any) -> dict[str, Any]: ...


def wav_request_metadata(query: str) -> dict[str, Any]:
    """Browser uploads go via a trusted backend; debug hints never enter this API."""
    metadata: dict[str, Any] = {}
    for key, value in parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=4):
        if key in metadata or key not in {"segment_id", "request_id", "start_ms", "end_ms"}:
            raise ValueError("Unknown or duplicated metadata")
        if key in {"start_ms", "end_ms"}:
            if not value.isascii() or not value.isdecimal() or len(value) > 15:
                raise ValueError("Expected a nonnegative millisecond timestamp")
            metadata[key] = int(value)
        else:
            if not value or len(value) > 256:
                raise ValueError("Invalid identifier")
            metadata[key] = value
    if "segment_id" not in metadata:
        raise ValueError("segment_id is required")
    return metadata


def create_server(
    router: ASREngine, port: int = 8766, *, engine_version: str = ROUTER_VERSION,
    allow_path_requests: bool = True,
    supports_context: bool = False,
    max_waiting: int | None = None,
) -> HTTPServer:
    # Legacy routers still serialize HTTP. Local Whisper can opt into a
    # separate bounded HTTP layer with a single shared inference worker.
    if max_waiting is not None and allow_path_requests:
        raise ValueError("Bounded service only accepts WAV requests")
    counter_keys = ("encoder_calls", "encoder_reuses", "feature_reuses", "language_reuses")
    recent: deque[tuple[float, bool, bool, dict[str, int], float]] = deque(maxlen=100)
    metrics_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(10)

        def handle(self) -> None:
            try:
                super().handle()
            except (ConnectionError, TimeoutError):
                # A cancelled probe or disconnected client cannot be answered.
                self.close_connection = True

        def log_message(self, *_: Any) -> None:
            pass  # Do not write request bodies, URL queries or transcripts to console.

        def respond(self, status: int, data: dict[str, Any], *, timing: tuple[float, float] | None = None) -> None:
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if timing is not None:
                self.send_header("Server-Timing", f"queue;dur={timing[0]:.3f}, decode;dur={timing[1]:.3f}")
            self.end_headers()
            self.wfile.write(payload)

        def authorized(self) -> bool:
            # Reject browser origins and rebinding; this is a local CLI service.
            return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}"} and not self.headers.get("Origin")

        def do_GET(self) -> None:
            if not self.authorized():
                return self.respond(403, {"error": "loopback_client_required"})
            if self.path != "/health":
                return self.respond(404, {"error": "not_found"})
            payload = {"status": "ready", "router_version": engine_version,
                       "models_loaded": {k: w.process is not None for k, w in router.workers.items()}}
            if supports_context:
                from .asr_context_transport import CONTEXT_VERSION
                payload["capabilities"] = {"asr_context": CONTEXT_VERSION}
            if isinstance(self.server, BoundedASRServer):
                payload["queue"] = self.server.snapshot()
            with metrics_lock:
                history = tuple(recent)
            if history:
                durations = sorted(row[0] for row in history)
                lo, hi = (math.ceil(len(history) * p) - 1 for p in (.50, .95))
                payload["recent"] = {
                    "samples": len(history), "p50_ms": durations[lo], "p95_ms": durations[hi],
                    "failed": sum(row[1] for row in history),
                    "fallbacks": sum(row[2] for row in history),
                }
                if "queue" in payload:
                    waits = sorted(row[4] for row in history)
                    payload["recent"].update(queue_p50_ms=waits[lo], queue_p95_ms=waits[hi])
                if all(row[3] for row in history):
                    payload["recent"].update({key: sum(row[3][key] for row in history) for key in counter_keys})
            self.respond(200, payload)

        def do_POST(self) -> None:
            if not self.authorized():
                return self.respond(403, {"error": "loopback_client_required"})
            if self.path.split("?", 1)[0] == "/v1/transcribe/wav":
                return self.transcribe_wav()
            if self.path != "/v1/transcribe" or not allow_path_requests:
                return self.respond(404, {"error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 16384:
                    raise ValueError("invalid body size")
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError("JSON required")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("JSON object required")
                result = router.transcribe(**payload)
                self.respond(503 if result["status"] == "failed" else 200, result)
            except (TypeError, ValueError, OSError, EOFError, wave.Error):
                self.respond(400, {"error": "invalid_local_segment_request"})

        def transcribe_wav(self) -> None:
            received = time.perf_counter()
            if self.headers.get_content_type() not in {"audio/wav", "audio/x-wav"}:
                return self.respond(415, {"error": "wav_content_type_required"})
            lengths = self.headers.get_all("Content-Length") or []
            if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
                return self.respond(400, {"error": "content_length_required"})
            try:
                length = int(lengths[0])
                if length <= 0:
                    raise ValueError("Empty body")
            except ValueError:
                return self.respond(400, {"error": "invalid_wav_request"})
            if length > MAX_WAV_BYTES:
                return self.respond(413, {"error": "wav_body_too_large"})
            try:
                body = self.rfile.read(length)
            except TimeoutError:
                return self.respond(408, {"error": "wav_read_timeout"})
            if len(body) != length:
                return self.respond(400, {"error": "incomplete_wav_body"})
            contexts = self.headers.get_all("X-ASR-Context") or []
            context = None
            if contexts:
                # A legacy server must not silently ignore requested biasing.
                # Drain the already bounded body before rejecting a context.
                # On Windows closing a socket with unread input can reset it
                # before the client receives the explicit 400/409 response.
                self.close_connection = True
                if not supports_context:
                    return self.respond(409, {"error": "asr_context_unsupported"})
                try:
                    from .asr_context_transport import decode_context_header
                    if len(contexts) != 1:
                        raise ValueError("Duplicate context header")
                    context = decode_context_header(contexts[0])
                except (ValueError, TypeError):
                    return self.respond(400, {"error": "invalid_asr_context"})
            try:
                metadata = wav_request_metadata(urlsplit(self.path).query)
            except ValueError:
                return self.respond(400, {"error": "invalid_wav_request"})
            idle = self.headers.get_all("X-ASR-Require-Idle") or []
            if idle and idle != ["1"]:
                return self.respond(400, {"error": "invalid_idle_requirement"})

            budgets = self.headers.get_all(QUEUE_TIMEOUT_HEADER) or []
            deadline = None
            if budgets:
                value = budgets[0]
                if (len(budgets) != 1 or not 1 <= len(value) <= 10 or not value.isascii()
                        or not value.isdecimal() or not 1 <= int(value) <= MAX_QUEUE_TIMEOUT_MS):
                    return self.respond(400, {"error": "invalid_queue_timeout"})
                deadline = received + int(value) / 1000

            def transcribe(wait_ms: float) -> tuple[dict, tuple[float, float]]:
                inbox = ensure_local_path(router.root, ".runtime/asr_uploads")
                inbox.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="request-", dir=inbox) as folder:
                    path = Path(folder) / "segment.wav"
                    path.write_bytes(body)
                    started = time.perf_counter()
                    result = router.transcribe(audio_path=path, **metadata,
                                               **({"context": context} if context is not None else {}))
                    elapsed = (time.perf_counter() - started) * 1000
                counters = {key: result.get(key) for key in counter_keys}
                if not all(type(n) is int and 0 <= n <= 10000 for n in counters.values()):
                    counters = {}
                fallback = result.get("context_decision") == "context_decode_failed_keep_unbiased"
                with metrics_lock:
                    recent.append((round(elapsed, 1), result["status"] == "failed", fallback,
                                   counters, round(wait_ms, 1)))
                return result, (wait_ms, elapsed)

            try:
                if isinstance(self.server, BoundedASRServer):
                    result, timing = self.server.dispatch(transcribe, require_idle=bool(idle), deadline=deadline)
                else:
                    result, timing = transcribe(0.0)
            except QueueExpired:
                return self.respond(504, {"error": "asr_queue_timeout"})
            except QueueFull:
                return self.respond(429, {"error": "asr_busy"})
            except (TypeError, ValueError, EOFError, wave.Error):
                return self.respond(400, {"error": "invalid_wav_segment"})
            except OSError:
                return self.respond(500, {"error": "asr_local_io_error"})
            except RuntimeError:
                return self.respond(503, {"error": "asr_engine_error"})
            self.respond(503 if result["status"] == "failed" else 200, {**result, "router_version": engine_version},
                         timing=timing if isinstance(self.server, BoundedASRServer) else None)

    address = ("127.0.0.1", port)
    server = (HTTPServer(address, Handler) if max_waiting is None
              else BoundedASRServer(address, Handler, max_waiting))
    server.timeout = 1
    return server


def run_batch(router: ASRRouter, manifest: Path, output: Path) -> dict[str, Any]:
    records = read_jsonl(manifest)
    if not records or any(r.get("split") != "dev" for r in records):
        raise ValueError("Development runner accepts dev only; final test requires a frozen protocol")
    if output.exists():
        raise FileExistsError("Refusing to overwrite predictions")
    results = []
    for record in records:
        results.append(router.transcribe(audio_path=record["clip_path"], segment_id=record["segment_id"],
            start_ms=record["start_ms"], end_ms=record["end_ms"]))
    write_jsonl(output, results)
    return {"segments": len(results), "failed": sum(r["status"] == "failed" for r in results)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--config", required=True)
    parser.add_argument("--trace", required=True, help="New private JSONL path under data/")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--debug-language-hints", action="store_true")
    parser.add_argument("--manifest", help="Optional dev manifest under data/ for automatic batch inference")
    parser.add_argument("--output", help="Required predictions path under data/ for batch inference")
    args = parser.parse_args()
    project = args.project.resolve()
    config = json.loads(ensure_local_path(project, args.config).read_text(encoding="utf-8"))
    trace = ensure_local_path(project / "data", args.trace)
    if trace.exists():
        raise FileExistsError("Use a new trace per service run")
    router = ASRRouter(project / "data", build_workers(project, config), trace, debug=args.debug_language_hints)
    server = None
    try:
        if args.manifest:
            if not args.output or args.debug_language_hints:
                raise ValueError("Batch requires output and automatic production routing")
            print(json.dumps(run_batch(router, ensure_local_path(project / "data", args.manifest),
                                      ensure_local_path(project / "data", args.output))))
        else:
            server = create_server(router, args.port)
            print(f"ASR loopback service ready on port {server.server_port}; models load on demand", flush=True)
            server.serve_forever()
    finally:
        if server:
            server.server_close()
        router.close()


if __name__ == "__main__":
    main()
