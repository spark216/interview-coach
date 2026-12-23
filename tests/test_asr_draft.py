from __future__ import annotations

import io
import json
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from interview_data_factory.asr_router import ASRRouter
from interview_data_factory.asr_service import create_server
from interview_data_factory.common import find_tool, sha256_file
from scripts.asr_api_demo import FIXTURES, FixtureWorker, pcm
from services.api.audio_segments import split_wav
from services.api.main import create_app
from services.api.model_adapters import ASRIntegrationError, LocalHTTPASRAdapter
from services.api.settings import Settings


def pcm_seconds(sample: int, seconds: int) -> bytes:
    return pcm_blocks((sample, seconds * 16000))


def pcm_blocks(*blocks: tuple[int, int]) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        for sample, frames in blocks:
            wav.writeframes(sample.to_bytes(2, "little", signed=True) * frames)
    return buffer.getvalue()


class TolerantFixtureWorker(FixtureWorker):
    """Lossy Opus changes sample values; choose the fixture by nearest 1000."""

    def predict(self, path):
        with wave.open(str(path), "rb") as wav:
            sample = int.from_bytes(wav.readframes(1), "little", signed=True)
        index = max(0, min(len(FIXTURES) - 1, round(sample) - 1000))
        sense, para = FIXTURES[index]
        if self.route == "paraformer_hotword10" and para is None:
            raise AssertionError("Unexpected Paraformer invocation for English")
        text = sense if self.route == "sensevoice" else para
        tag = "en" if para is None else "zh"
        return {
            "text": text,
            "raw_text": f"<|{tag}|>{text}" if self.route == "sensevoice" else text,
            "model_id": f"fixture/{self.route}", "model_revision": "fixture",
            "confidence": None, "decoding_config": {"hotword_mode": "terms_only"},
        }


class ASRDraftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        upstream = self.root / "upstream"
        upstream.mkdir()
        self.router = ASRRouter(upstream, {
            "sensevoice": TolerantFixtureWorker("sensevoice"),
            "paraformer_hotword10": TolerantFixtureWorker("paraformer_hotword10"),
        }, upstream / "trace.jsonl")
        self.server = create_server(self.router, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.settings = Settings(
            runtime_dir=self.root / "runtime",
            api_token="test-token",
            asr_url=f"http://127.0.0.1:{self.server.server_port}",
            asr_timeout_s=3,
        )
        self.client = TestClient(create_app(self.settings), base_url="http://127.0.0.1")
        self.client.headers.update({"X-Interview-Token": "test-token"})

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.router.close()
        self.temp.cleanup()

    def draft(self, audio: bytes, mime="audio/wav", *, segmented=False):
        url = "/api/asr/draft?segmented=true" if segmented else "/api/asr/draft"
        return self.client.post(url, files={"file": ("recording.wav", audio, mime)})

    def assert_temp_clean(self):
        for name in ("uploads", "asr_tmp"):
            root = self.settings.runtime_dir / name
            if root.exists():
                self.assertEqual(list(root.rglob("*")), [], f"temporary files remain in {name}")

    def test_language_sequence_and_no_attempt_created(self):
        expected = [("en", "en"), ("zh", "zh"), ("mixed", "mixed"), ("en", "en")]
        for index, (language, _) in enumerate(expected):
            response = self.draft(pcm(1000 + index))
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["language_guess"], language)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(set(result), {"request_id", "segment_id", "status", "text", "language_guess", "needs_review"})
            if language == "mixed":
                self.assertIn("Transformer", result["text"])
        self.assertEqual(self.client.get("/api/dashboard").json()["answers_count"], 0)
        self.assert_temp_clean()

    def test_silence_and_long_recording(self):
        response = self.draft(pcm(0))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "silence")
        self.assertEqual(response.json()["text"], "")
        response = self.draft(pcm_seconds(1000, 31))
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(response.json()["error"]["code"], "audio_too_long")
        self.assert_temp_clean()

    def test_segmented_boundaries_and_last_pause(self):
        exact = self.draft(pcm_seconds(1000, 30), segmented=True)
        self.assertEqual(exact.status_code, 200, exact.text)
        self.assertEqual(len(exact.json()["segments"]), 1)
        self.assertEqual(exact.json()["duration_ms"], 30_000)

        sample = pcm_blocks((1000, 454400), (0, 6400), (1001, 35200))
        response = self.draft(sample, segmented=True)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "ok")
        self.assertEqual([(p["start_ms"], p["end_ms"]) for p in result["segments"]], [(0, 28_600), (28_600, 31_000)])
        with wave.open(io.BytesIO(sample), "rb") as original:
            expected = original.readframes(original.getnframes())
        frames = []
        for segment in split_wav(sample):
            with wave.open(io.BytesIO(segment.wav_bytes), "rb") as wav:
                frames.append(wav.readframes(wav.getnframes()))
        self.assertEqual(b"".join(frames), expected)

        maximum = self.draft(pcm_seconds(0, 120), segmented=True)
        self.assertEqual(maximum.status_code, 200, maximum.text)
        self.assertEqual(maximum.json()["status"], "silence")
        self.assertEqual(maximum.json()["duration_ms"], 120_000)
        self.assertTrue(all(part["status"] == "silence" for part in maximum.json()["segments"]))

        over_limit = self.draft(pcm_seconds(1000, 121), segmented=True)
        self.assertEqual(over_limit.status_code, 413, over_limit.text)
        self.assertEqual(over_limit.json()["error"]["code"], "audio_too_long")
        self.assert_temp_clean()

    def test_segmented_ninety_seconds_keeps_language_and_offsets(self):
        response = self.draft(pcm_blocks((1000, 480000), (1001, 480000), (1002, 480000)), segmented=True)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["language_guess"], "mixed")
        self.assertEqual(result["duration_ms"], 90_000)
        segments = result["segments"]
        self.assertEqual([(p["start_ms"], p["end_ms"]) for p in segments],
                         [(0, 30_000), (30_000, 60_000), (60_000, 90_000)])
        self.assertEqual([part["language_guess"] for part in segments], ["en", "zh", "mixed"])
        self.assertEqual(len({part["request_id"] for part in segments}), 3)
        self.assertEqual(result["text"], "\n".join(part["text"] for part in segments))
        self.assertEqual(self.client.get("/api/dashboard").json()["answers_count"], 0)
        self.assert_temp_clean()

    def test_retry_requests_only_the_matching_segment(self):
        sample = pcm_blocks((1000, 480000), (1001, 480000), (1002, 480000))
        original = self.draft(sample, segmented=True).json()["segments"][1]
        url = f"/api/asr/draft/segments/{original['segment_id']}/retry"
        mismatch = self.client.post(url, files={"file": ("different.wav", pcm(1000), "audio/wav")})
        self.assertEqual(mismatch.status_code, 400)
        response = self.client.post(url, files={"file": ("recording.wav", sample, "audio/wav")})
        self.assertEqual(response.status_code, 200, response.text)
        retry = response.json()
        self.assertEqual(retry["segment_id"], original["segment_id"])
        self.assertNotEqual(retry["request_id"], original["request_id"])
        self.assertEqual((retry["start_ms"], retry["end_ms"]), (30_000, 60_000))
        trace = [json.loads(line) for line in self.router.trace_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(trace), 4)
        self.assertEqual(trace[-1]["request_id"], retry["request_id"])
        self.assert_temp_clean()

    def test_submillisecond_tail_keeps_strict_offset_order(self):
        sample = pcm_blocks((1000, 480001))
        first, last = split_wav(sample)
        self.assertLessEqual(first.end_ms, 30_000)
        self.assertEqual(first.end_ms, last.start_ms)
        self.assertLess(last.start_ms, last.end_ms)

    def test_webm_is_transcoded(self):
        source = self.root / "source.wav"
        target = self.root / "source.webm"
        source.write_bytes(pcm(1001))
        subprocess.run([
            find_tool("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-y", "-i", str(source), "-c:a", "libopus", str(target),
        ], check=True, capture_output=True, timeout=30)
        response = self.client.post(
            "/api/asr/draft", files={"file": ("recording.webm", target.read_bytes(), "audio/webm")}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "ok")
        self.assertTrue(response.json()["text"])
        self.assert_temp_clean()

    def test_saved_audio_uses_same_adapter(self):
        created = self.client.post("/api/practice/attempts", json={
            "topic_id": "transformer", "question_id": "transformer-main",
            "manual_transcript": "人工稿", "self_score": 1,
        }).json()
        uploaded = self.client.post(
            f"/api/attempts/{created['id']}/audio", files={"file": ("answer.wav", pcm(1002), "audio/wav")}
        )
        self.assertEqual(uploaded.status_code, 201)
        response = self.client.post("/api/models/asr/transcribe", json={"attempt_id": created["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["language_guess"], "mixed")

    def test_unconfigured_and_disconnected(self):
        with tempfile.TemporaryDirectory() as other:
            client = TestClient(create_app(Settings(runtime_dir=Path(other), api_token="test-token")), base_url="http://127.0.0.1")
            client.headers.update({"X-Interview-Token": "test-token"})
            response = client.post("/api/asr/draft", files={"file": ("a.wav", pcm(1000), "audio/wav")})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "model_not_configured")
            client.close()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            unused_port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as other:
            settings = Settings(runtime_dir=Path(other), api_token="test-token", asr_url=f"http://127.0.0.1:{unused_port}", asr_timeout_s=0.2)
            client = TestClient(create_app(settings), base_url="http://127.0.0.1")
            client.headers.update({"X-Interview-Token": "test-token"})
            response = client.post("/api/asr/draft", files={"file": ("a.wav", pcm(1000), "audio/wav")})
            self.assertIn(response.status_code, (503, 504))
            self.assertIn(response.json()["error"]["code"], ("asr_unavailable", "asr_timeout"))
            client.close()


class ErrorHandler(BaseHTTPRequestHandler):
    status = 503
    delay = 0.0
    calls = 0

    def do_POST(self):
        type(self).calls += 1
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        if self.delay:
            time.sleep(self.delay)
        payload = json.dumps({"status": "failed"}).encode()
        try:
            self.send_response(self.status)
            if self.status in {301, 302, 303, 307, 308}:
                self.send_header("Location", "https://example.com/should-not-follow")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *_):
        pass


class ASRAdapterErrorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.audio = Path(self.temp.name) / "audio.wav"
        self.audio.write_bytes(pcm(1000))
        ErrorHandler.calls = 0
        ErrorHandler.delay = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ErrorHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def adapter(self, timeout=1):
        return LocalHTTPASRAdapter(
            f"http://127.0.0.1:{self.server.server_port}", Path(self.temp.name), timeout_s=timeout
        )

    def test_upstream_status_and_no_retry_or_redirect(self):
        for status, expected in ((400, "asr_invalid_segment"), (408, "asr_timeout"), (413, "audio_too_long"),
                                 (415, "asr_contract_error"), (302, "asr_contract_error"), (503, "asr_unavailable"),
                                 (429, "asr_busy")):
            with self.subTest(status=status):
                ErrorHandler.status = status
                ErrorHandler.calls = 0
                with self.assertRaises(ASRIntegrationError) as caught:
                    self.adapter().transcribe(self.audio, "request-id")
                self.assertEqual(caught.exception.code, expected)
                self.assertEqual(ErrorHandler.calls, 1)

    def test_timeout_does_not_retry(self):
        ErrorHandler.status = 200
        ErrorHandler.delay = 0.3
        ErrorHandler.calls = 0
        with self.assertRaises(ASRIntegrationError) as caught:
            self.adapter(timeout=0.05).transcribe(self.audio, "request-id")
        self.assertEqual(caught.exception.code, "asr_timeout")
        self.assertEqual(ErrorHandler.calls, 1)

    def test_segment_retry_checks_health_before_submitting_audio(self):
        segment_id = f"retest-{sha256_file(self.audio)[:24]}-1"
        with self.assertRaises(ASRIntegrationError) as caught:
            self.adapter().retry_segment(self.audio, "request-id", segment_id)
        self.assertEqual(caught.exception.code, "asr_retry_pending")
        self.assertEqual(ErrorHandler.calls, 0)

    def test_segment_failure_keeps_successes_and_timeout_stops_dispatch(self):
        self.audio.write_bytes(pcm_seconds(1000, 90))
        for code, uncertain, statuses in [
            ("asr_unavailable", False, ["ok", "failed", "ok"]),
            ("asr_timeout", True, ["ok", "failed", "not_attempted"]),
            ("asr_busy", False, ["ok", "failed", "not_attempted"]),
        ]:
            with self.subTest(code=code):
                adapter = self.adapter(timeout=3)
                calls = []

                def transcribe(wav_bytes, segment_id, request_id, timeout, *, start_ms, end_ms):
                    calls.append((start_ms, end_ms))
                    if len(calls) == 2:
                        raise ASRIntegrationError(code, 503, "模拟失败", True, delivery_uncertain=uncertain)
                    return {
                        "segment_id": segment_id, "request_id": request_id,
                        "status": "ok", "text": f"part {start_ms}", "language_guess": "en", "needs_review": False,
                    }

                with patch.object(adapter, "_transcribe_wav", side_effect=transcribe):
                    result = adapter.transcribe(self.audio, "request-id", segmented=True)
                self.assertEqual(result["status"], "partial")
                self.assertTrue(result["needs_review"])
                self.assertEqual([part["status"] for part in result["segments"]], statuses)
                self.assertEqual(result["segments"][1]["error"]["code"], code)
                self.assertIn("[待补转 30000–60000 ms]", result["text"])
                self.assertEqual(len(calls), 2 if statuses[-1] == "not_attempted" else 3)


if __name__ == "__main__":
    unittest.main()
