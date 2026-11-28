from __future__ import annotations

import json
import mimetypes
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .annotations import AnnotationStore, RevisionConflict
from .common import ensure_local_path, read_jsonl
from .gold import load_gold_sample
from .review_sample import load_review_sample

_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
_STATIC_DIRECTORY = Path(__file__).resolve().parent / "static"


class ReviewApplication:
    def __init__(self, root: Path, namespace: str = "review_v1"):
        self.root = root.resolve()
        loader = load_gold_sample if namespace == "gold_v1" else load_review_sample
        self.samples = {sample["segment_id"]: sample for sample in loader(root)}
        suggestion_path = self.root / "manifests" / "review_suggestions_v1.jsonl"
        if suggestion_path.is_file():
            for suggestion in read_jsonl(suggestion_path):
                if suggestion["segment_id"] in self.samples:
                    self.samples[suggestion["segment_id"]].update(suggestion)
        self.store = AnnotationStore(root, namespace=namespace)
        self.token = secrets.token_urlsafe(32)

    def state(self) -> dict[str, Any]:
        sample_values = []
        for sample in sorted(self.samples.values(), key=lambda item: (item["video_id"], item["start_ms"], item["segment_id"])):
            annotation = self.store.get(sample["segment_id"])
            sample_values.append({**sample, "annotation_record": annotation})
        return {
            "samples": sample_values,
            "progress": self.store.progress(list(self.samples)),
            "privacy": "loopback-only",
        }


def create_server(root: Path, host: str = "127.0.0.1", port: int = 8765, namespace: str = "review_v1") -> ThreadingHTTPServer:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Review server only supports loopback hosts")
    application = ReviewApplication(root, namespace=namespace)

    class Handler(BaseHTTPRequestHandler):
        server_version = "LocalReview/1.0"

        def log_message(self, format_string: str, *args: Any) -> None:
            path = urlparse(self.path).path
            print(f"{self.command} {path} {args[1] if len(args) > 1 else ''}")

        def _security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; media-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )

        def _json(self, status: int, value: Any) -> None:
            payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._security_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _host_allowed(self) -> bool:
            host = self.headers.get("Host", "").split(":", 1)[0].strip("[]").lower()
            return host in {"127.0.0.1", "localhost", "::1"}

        def _token_allowed(self, header_required: bool = True) -> bool:
            supplied = self.headers.get("X-Review-Token", "")
            if not supplied:
                supplied = parse_qs(urlparse(self.path).query).get("token", [""])[0]
            return bool(supplied) and secrets.compare_digest(supplied, application.token)

        def _authorize(self) -> bool:
            if not self._host_allowed() or not self._token_allowed():
                self._json(403, {"error": "Local token required"})
                return False
            return True

        def _static(self, filename: str, content_type: str) -> None:
            path = _STATIC_DIRECTORY / filename
            content = path.read_bytes()
            if filename == "review.html":
                content = content.replace(b"__REVIEW_TOKEN__", application.token.encode("ascii"))
            self.send_response(200)
            self._security_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def _media(self, path: Path) -> None:
            size = path.stat().st_size
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            range_header = self.headers.get("Range")
            start, end = 0, size - 1
            partial = False
            if range_header:
                match = _RANGE.match(range_header)
                if not match:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    suffix = int(last)
                    start = max(0, size - suffix)
                if start >= size or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                partial = True
            length = end - start + 1
            self.send_response(206 if partial else 200)
            self._security_headers()
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with path.open("rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining:
                    chunk = handle.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if not self._host_allowed():
                self._json(403, {"error": "Loopback host required"})
                return
            if parsed.path == "/":
                self._static("review.html", "text/html; charset=utf-8")
                return
            if parsed.path == "/review.js":
                self._static("review.js", "text/javascript; charset=utf-8")
                return
            if parsed.path == "/review.css":
                self._static("review.css", "text/css; charset=utf-8")
                return
            if parsed.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if not self._authorize():
                return
            query = parse_qs(parsed.query)
            if parsed.path == "/api/state":
                self._json(200, application.state())
                return
            if parsed.path == "/media/segment":
                segment_id = query.get("id", [""])[0]
                sample = application.samples.get(segment_id)
                if not sample:
                    self._json(404, {"error": "Unknown segment"})
                    return
                self._media(ensure_local_path(application.root, sample["clip_path"]))
                return
            if parsed.path == "/media/video":
                video_id = query.get("id", [""])[0]
                matches = [sample for sample in application.samples.values() if sample["video_id"] == video_id]
                if not matches:
                    self._json(404, {"error": "Unknown video"})
                    return
                self._media(ensure_local_path(application.root, matches[0]["source_path"]))
                return
            self._json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not self._authorize():
                return
            if parsed.path != "/api/annotation":
                self._json(404, {"error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > 65536:
                self._json(413, {"error": "Invalid request size"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                segment_id = payload.pop("segment_id")
                sample = application.samples[segment_id]
                record = application.store.save(sample, payload)
                self._json(200, {"record": record, "progress": application.store.progress(list(application.samples))})
            except KeyError:
                self._json(404, {"error": "Unknown segment"})
            except RevisionConflict as exc:
                self._json(409, {"error": "Revision conflict", "current": exc.current})
            except (ValueError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})
            except (BrokenPipeError, ConnectionResetError):
                return

        def do_OPTIONS(self) -> None:
            self._json(403, {"error": "Cross-origin requests are not allowed"})

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.review_application = application
    return server


def run_review_server(root: Path, host: str, port: int, open_browser: bool = True, namespace: str = "review_v1") -> None:
    server = create_server(root, host=host, port=port, namespace=namespace)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Local review server: {url}", flush=True)
    print("Data and annotations never leave this machine. Press Ctrl+C to stop.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
