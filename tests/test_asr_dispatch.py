from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from interview_data_factory.asr_context_transport import CONTEXT_VERSION, context_wire_hash
from interview_data_factory.asr_dispatch import QueueExpired
from interview_data_factory.asr_service import create_server
from scripts.asr_service_bench import benchmark, samples, summarize
from services.api.model_adapters import ASRIntegrationError, LocalHTTPASRAdapter


class BlockingEngine:
    def __init__(self, root):
        self.root, self.workers = root, {}
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.calls = []
        self.threads = set()

    def transcribe(self, *, audio_path, segment_id, request_id, **_):
        self.threads.add(threading.get_ident())
        self.calls.append((request_id, audio_path.read_bytes()))
        if request_id == "first":
            self.entered.set()
            if not self.resume.wait(10):
                raise RuntimeError("Test gate did not open")
        if request_id == "fail":
            raise RuntimeError("not sent to clients")
        return {"request_id": request_id, "segment_id": segment_id, "text": "synthetic",
                "status": "ok", "language_guess": "en"}


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engine = BlockingEngine(Path(self.folder.name))
        self.server = create_server(self.engine, 0, supports_context=True, allow_path_requests=False, max_waiting=1)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.01,), daemon=True)
        self.thread.start()
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.adapter = LocalHTTPASRAdapter(f"http://127.0.0.1:{self.server.server_port}", self.engine.root, timeout_s=3)

    def tearDown(self):
        self.engine.resume.set()
        self.pool.shutdown(wait=True)
        self.server.shutdown()
        self.thread.join(2)
        self.server.server_close()
        self.folder.cleanup()

    def post(self, key, **headers):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request("POST", "/v1/transcribe/wav?segment_id=sample&request_id=" + key,
                         ("private-" + key).encode(), {"Content-Type": "audio/wav", **headers})
            response = conn.getresponse()
            return response.status, json.loads(response.read()), response.getheader("Server-Timing")
        finally:
            conn.close()

    def block_first(self):
        first = self.pool.submit(self.post, "first")
        self.assertTrue(self.engine.entered.wait(3))
        return first

    def wait_for_queue(self, size, server=None):
        server = server or self.server
        deadline = time.monotonic() + 3
        while server.snapshot()["waiting"] != size and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertEqual(server.snapshot()["waiting"], size)

    def test_expiry_releases_the_only_waiting_slot_before_the_running_call_finishes(self):
        first = self.block_first()
        response = self.post("expired", **{"X-ASR-Queue-Timeout-Ms": "40"})
        self.assertEqual(response, (504, {"error": "asr_queue_timeout"}, None))
        self.assertFalse(first.done())
        health = self.adapter.probe()
        self.assertEqual(health["queue"], {"active": 1, "waiting": 0, "max_waiting": 1,
                                           "rejected": 0, "expired": 1})
        self.assertNotIn("recent", health)
        self.assertEqual(self.engine.calls, [("first", b"private-first")])
        fresh = self.pool.submit(self.post, "fresh")
        self.wait_for_queue(1)
        self.engine.resume.set()
        self.assertEqual([f.result(timeout=3)[0] for f in (first, fresh)], [200, 200])
        self.assertEqual([name for name, _ in self.engine.calls], ["first", "fresh"])
        self.assertEqual(self.adapter.probe()["recent"]["samples"], 2)
        self.assertEqual(list((self.engine.root / ".runtime/asr_uploads").iterdir()), [])

    def test_adapter_timeout_does_not_leave_an_orphaned_decode(self):
        first = self.block_first()
        with self.assertRaises(ASRIntegrationError) as error:
            self.adapter._transcribe_wav(b"unused", "sample", "expired", .08)
        self.assertEqual((error.exception.code, error.exception.retryable), ("asr_timeout", True))
        deadline = time.monotonic() + 3
        while not self.server.snapshot()["expired"] and time.monotonic() < deadline:
            time.sleep(.005)
        self.assertEqual(self.server.snapshot()["expired"], 1)
        self.wait_for_queue(0)
        self.assertFalse(first.done())
        self.engine.resume.set()
        self.assertEqual(first.result(timeout=3)[0], 200)
        self.assertEqual([name for name, _ in self.engine.calls], ["first"])

    def test_expiry_after_start_does_not_abort_running_work(self):
        with patch("interview_data_factory.asr_dispatch.perf_counter", return_value=2.) as clock:
            def running(wait):
                clock.return_value = 10.
                return "complete"

            self.assertEqual(self.server.dispatch(running, deadline=3.), "complete")
            self.assertEqual(self.server.snapshot()["expired"], 0)

    def test_worker_rechecks_budget_and_releases_ticket_if_submit_fails(self):
        def unused(wait):
            self.fail("expired job reached the model")

        with patch("interview_data_factory.asr_dispatch.perf_counter", side_effect=[1., 1.1, 1.2]):
            with self.assertRaises(QueueExpired):
                self.server.dispatch(unused, deadline=1.2)
        self.assertEqual(self.server.snapshot()["expired"], 1)
        with patch.object(self.server._inference, "submit") as submit, self.assertRaises(QueueExpired):
            self.server.dispatch(unused, deadline=0)
        submit.assert_not_called()
        with patch.object(self.server._inference, "submit", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.server.dispatch(unused)
        self.assertEqual(self.server.snapshot()["active"], 0)
        self.assertEqual(self.post("fresh")[0], 200)

    def test_expiring_one_waiter_preserves_fifo_order_and_running_work(self):
        order = []
        gate = threading.Event()
        entered = threading.Event()

        def active(_):
            entered.set()
            self.assertTrue(gate.wait(5))
            order.append("first")

        def enqueue(name):
            return server.dispatch(lambda _: order.append(name))

        with create_server(self.engine, 0, allow_path_requests=False, max_waiting=2) as server, \
                ThreadPoolExecutor(max_workers=3) as clients:
            first = clients.submit(server.dispatch, active, deadline=time.perf_counter() + 1)
            try:
                self.assertTrue(entered.wait(2))
                second = clients.submit(enqueue, "second")
                self.wait_for_queue(1, server)
                with self.assertRaises(QueueExpired):
                    server.dispatch(lambda _: order.append("stale"), deadline=time.perf_counter() + .03)
                third = clients.submit(enqueue, "third")
                self.wait_for_queue(2, server)
            finally:
                gate.set()
            for result in (first, second, third):
                result.result(timeout=3)
            self.assertEqual(order, ["first", "second", "third"])
            self.assertEqual(server.snapshot()["expired"], 1)

    def test_invalid_and_duplicate_budgets_never_reach_the_model(self):
        for value in ("", "0", "-1", "1.5", "nan", "2147483648", "1,2", "9" * 12):
            with self.subTest(value=value):
                self.assertEqual(self.post("bad", **{"X-ASR-Queue-Timeout-Ms": value})[0], 400)
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.putrequest("POST", "/v1/transcribe/wav?segment_id=sample")
            conn.putheader("Content-Type", "audio/wav")
            conn.putheader("Content-Length", "1")
            for _ in range(2):
                conn.putheader("X-ASR-Queue-Timeout-Ms", "500")
            conn.endheaders(b"x")
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.server.snapshot()["expired"], 0)

    def test_busy_probe_is_live_and_overflow_does_not_reach_model(self):
        first = self.block_first()
        # The engine cannot finish until this test unblocks it. A health probe
        # that shares the inference queue would timeout here.
        self.assertEqual(self.adapter.probe()["queue"], {"active": 1, "waiting": 0, "max_waiting": 1, "rejected": 0, "expired": 0})
        self.adapter._check_context_ready()
        second = self.pool.submit(self.post, "second")
        self.wait_for_queue(1)
        self.assertEqual(self.post("third"), (429, {"error": "asr_busy"}, None))
        self.assertEqual(self.engine.calls, [("first", b"private-first")])
        self.assertEqual(self.adapter.probe()["queue"]["rejected"], 1)
        self.engine.resume.set()
        for received, expected in [(first, "first"), (second, "second")]:
            status, data, timing = received.result(timeout=3)
            self.assertEqual((status, data["request_id"]), (200, expected))
            self.assertRegex(timing, r"^queue;dur=[0-9.]+, decode;dur=[0-9.]+$")
        self.assertEqual(self.engine.calls, [("first", b"private-first"), ("second", b"private-second")])
        self.assertEqual(len(self.engine.threads), 1)
        self.assertEqual(list((self.engine.root / ".runtime/asr_uploads").iterdir()), [])
        health = self.adapter._health()
        self.assertEqual(health["queue"], {"active": 0, "waiting": 0, "max_waiting": 1, "rejected": 1, "expired": 0})
        self.assertEqual(health["recent"]["samples"], 2)
        self.assertGreater(health["recent"]["queue_p95_ms"], 0)
        for key in ("private", "first", "second", "synthetic"):
            self.assertNotIn(key, json.dumps(health))

    def test_retry_checks_idle_twice_and_does_not_enqueue_behind_original(self):
        self.adapter._check_retry_ready()
        first = self.block_first()
        with self.assertRaises(ASRIntegrationError) as error:
            self.adapter._check_retry_ready()
        self.assertEqual(error.exception.code, "asr_retry_pending")
        # Simulate a new job arriving between the health probe and the POST.
        with self.assertRaises(ASRIntegrationError) as raced:
            self.adapter._transcribe_wav(b"demo", "sample", "retry", 2, require_idle=True)
        self.assertEqual(raced.exception.code, "asr_retry_pending")
        self.assertTrue(raced.exception.retryable)
        self.assertEqual(self.server.snapshot()["waiting"], 0)
        self.engine.resume.set()
        self.assertEqual(first.result(timeout=3)[0], 200)
        self.adapter._check_retry_ready()
        self.assertEqual(self.adapter._transcribe_wav(b"demo", "sample", "retry", 2, require_idle=True)["text"],
                         "synthetic")
        self.assertEqual(self.engine.calls, [("first", b"private-first"), ("retry", b"demo")])

    def test_failed_inference_and_invalid_headers_release_resources(self):
        self.assertEqual(self.post("bad", **{"X-ASR-Require-Idle": "true"})[0], 400)
        self.assertEqual(self.post("bad", Origin="https://example.com")[0], 403)
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.post("fail"), (503, {"error": "asr_engine_error"}, None))
        self.assertEqual(self.server.snapshot()["active"], 0)
        self.assertEqual(list((self.engine.root / ".runtime/asr_uploads").iterdir()), [])
        self.assertEqual(self.post("next")[0], 200)

    def test_invalid_limits_and_legacy_path_mode(self):
        for value in (-1, 9, 1.5, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                create_server(self.engine, 0, allow_path_requests=False, max_waiting=value)
        with self.assertRaises(ValueError):
            create_server(self.engine, 0, max_waiting=1)
        with create_server(self.engine, 0, allow_path_requests=False, max_waiting=0) as single:
            self.assertEqual(single.snapshot()["max_waiting"], 0)


class ServiceBenchmarkTests(unittest.TestCase):
    def test_aggregate_requires_server_timing_for_the_bounded_mode(self):
        rows = [{"ready": True, "probe_ms": 2, "timings": [{"http_ms": 25}]},
                {"ready": False, "probe_ms": 1004, "timings": [{"http_ms": 32}]}]
        result = summarize(rows, False)
        self.assertEqual(result["ready"], 1)
        self.assertEqual(result["probe_ms"], {"p50": 2, "p95": 1004})
        self.assertEqual(result["http_ms"]["p95"], 32)
        with self.assertRaises(ValueError):
            summarize(rows, True)
        rows[0]["probe_ms"] = float("nan")
        with self.assertRaises(ValueError):
            summarize(rows, False)

    def test_input_selection_excludes_controls_and_modified_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            wav = folder / "sample.wav"
            wav.write_bytes(b"modified")
            request = {"case_id": "synthetic", "arm": "grounded", "hotwords": ["example"]}
            audio = {"variant": "original_tts", "audio_source": "preinstalled_sapi",
                     "audio_sha256": "0" * 64, "duration_s": 1}
            with patch("scripts.asr_service_bench.load_jobs", return_value=[(request, audio, wav)] * 4):
                with self.assertRaisesRegex(ValueError, "changed"):
                    samples(folder, folder)
                for key, value in (("variant", "noisy"), ("audio_source", "known_no_speech")):
                    with patch.dict(audio, {key: value}), self.assertRaisesRegex(ValueError, "four"):
                        samples(folder, folder)

    def test_live_benchmark_keeps_comparisons_in_memory(self):
        class Synthetic:
            workers = {}

            def transcribe(self, *, request_id, segment_id, context, **_):
                # Release the first model call once the real probe starts.
                self.probe_started.wait(3)
                return {"request_id": request_id, "segment_id": segment_id, "text": "no-text-in-report",
                        "status": "ok", "context_decode_performed": True, "context_decision": "in-memory",
                        "context_wire_hash": context_wire_hash(context)}

        engine = Synthetic()
        engine.probe_started = threading.Event()
        wire = {"version": CONTEXT_VERSION, "profile_hash": "b" * 64, "hotwords": ["example"],
                "whisper_prompt": "example", "language_policy": "auto"}
        original = LocalHTTPASRAdapter.probe

        def release(adapter):
            engine.probe_started.set()
            return original(adapter)

        from scripts.asr_service_bench import burst

        def arm(*args):
            engine.probe_started.clear()
            return burst(*args)

        engine.probe_started.set()
        with tempfile.TemporaryDirectory() as tmp, patch.object(LocalHTTPASRAdapter, "probe", release), \
                patch("scripts.asr_service_bench.burst", arm):
            engine.root = Path(tmp)
            report = benchmark(engine, [(b"fixture", wire)] * 4, 1)
        self.assertEqual(report["paired_requests"], 7)
        self.assertEqual(report["results"]["4"]["bounded"]["requests"], 4)
        for forbidden in ("no-text-in-report", "in-memory", "example", "fixture", wire["profile_hash"]):
            self.assertNotIn(forbidden, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
