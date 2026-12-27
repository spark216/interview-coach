from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from services.api.model_adapters import ASRIntegrationError, LocalHTTPASRAdapter, ModelRegistry, ModelUnavailable
from services.api.settings import Settings, validate_loopback_url


class ModelAdapterTests(unittest.TestCase):
    def test_default_status_and_explicit_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = ModelRegistry(Settings(runtime_dir=Path(temp), api_token="test"))
            status = registry.status()
            self.assertEqual(status["mode"], "local_only")
            self.assertTrue(all(item["status"] == "not_configured" for item in status["capabilities"]))
            self.assertTrue(all(not item["ready"] for item in status["capabilities"]))
            with self.assertRaises(ModelUnavailable) as caught:
                registry.tts.synthesize("测试", "request-1")
            self.assertEqual(caught.exception.code, "model_not_configured")

    def test_configured_is_not_claimed_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            registry = ModelRegistry(Settings(
                runtime_dir=Path(temp), api_token="test", asr_url="http://127.0.0.1:8766"
            ))
            asr = next(item for item in registry.status()["capabilities"] if item["capability"] == "asr")
            self.assertTrue(asr["configured"])
            self.assertFalse(asr["ready"])
            self.assertEqual(asr["status"], "configured_unverified")
            self.assertIsInstance(registry.asr, LocalHTTPASRAdapter)

    def test_remote_model_urls_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_loopback_url("https://example.com/model", "TEST_MODEL_URL")
        with self.assertRaises(ValueError):
            validate_loopback_url("http://u:p@127.0.0.1:9000", "TEST_MODEL_URL")
        self.assertEqual(
            validate_loopback_url("http://127.0.0.1:9000/", "TEST_MODEL_URL"),
            "http://127.0.0.1:9000",
        )

    def test_concurrent_probe_keeps_only_bounded_queue_metrics(self):
        adapter = LocalHTTPASRAdapter("http://127.0.0.1:8766", Path("."))
        queue = {"active": 1, "waiting": 1, "max_waiting": 3, "rejected": 1, "trace": "hidden"}
        recent = {"samples": 2, "failed": 0, "fallbacks": 0, "p50_ms": 10, "p95_ms": 20,
                  "queue_p50_ms": 1, "queue_p95_ms": 15}
        health = {"queue": queue, "recent": recent}
        with patch.object(adapter, "_health", return_value=health):
            probe = adapter.probe()
            self.assertEqual(probe["queue"]["waiting"], 1)
            self.assertEqual(probe["recent"]["queue_p95_ms"], 15)
            self.assertNotIn("hidden", str(probe))
            self.assertNotIn("expired", probe["queue"])
            with patch.dict(queue, {"expired": 2}):
                self.assertEqual(adapter.probe()["queue"]["expired"], 2)
            for bad in (True, -1, 2**31, "3", 1.5):
                with self.subTest(bad=bad), patch.dict(queue, {"expired": bad}):
                    self.assertNotIn("expired", adapter.probe()["queue"])
            for key, value in (("active", False), ("active", 0), ("waiting", 4), ("max_waiting", 9),
                               ("waiting", -1), ("rejected", 2**31), ("rejected", "2")):
                with self.subTest(key=key, value=value), patch.dict(queue, {key: value}):
                    self.assertNotIn("queue", adapter.probe())
                    self.assertNotIn("queue_p50_ms", adapter.probe()["recent"])
                    with self.assertRaises(ASRIntegrationError):
                        adapter._check_retry_ready()
            for value in (False, 0, float("nan"), float("inf"), -1, "45"):
                with self.subTest(value=value), patch.dict(recent, {"queue_p95_ms": value}):
                    result = adapter.probe()["recent"]
                    self.assertNotIn("queue_p50_ms", result)
                    self.assertEqual(result["samples"], 2)
        with patch.object(adapter, "_health", return_value={"status": "ready"}):
            adapter._check_retry_ready()

    def test_health_check_distinguishes_fixture_and_does_not_forward_upstream_data(self):
        adapter = LocalHTTPASRAdapter("http://127.0.0.1:8766", Path("."))
        with patch.object(adapter, "_health", return_value=None):
            self.assertFalse(adapter.probe()["ready"])
        with patch.object(adapter, "_health", return_value={"router_version": "fixture-v1"}):
            self.assertEqual(adapter.probe()["status"], "fixture")
            self.assertFalse(adapter.probe()["ready"])
        health = {"router_version": "/local/hidden", "debug": "hidden",
                  "recent": {"samples": 4, "p50_ms": 10, "p95_ms": 20, "failed": 1,
                             "fallbacks": 2, "trace": "hidden"}}
        with patch.object(adapter, "_health", return_value=health):
            result = adapter.probe()
            self.assertTrue(result["ready"])
            self.assertEqual(result["recent"]["p95_ms"], 20)
            self.assertNotIn("hidden", str(result))
            compute = {"encoder_calls": 5, "encoder_reuses": 4, "feature_reuses": 2, "language_reuses": 1}
            with patch.dict(health["recent"], compute):
                self.assertEqual(adapter.probe()["recent"]["encoder_calls"], 5)
                self.assertNotIn("trace", adapter.probe()["recent"])
                for invalid in (-1, 1_000_000, False, "4", 0.25):
                    with patch.dict(health["recent"], {"feature_reuses": invalid}):
                        self.assertNotIn("encoder_calls", adapter.probe()["recent"])
            for key, value in (("samples", True), ("failed", -1), ("p95_ms", float("nan")),
                               ("p50_ms", 999), ("fallbacks", 5)):
                with self.subTest(key=key), patch.dict(health["recent"], {key: value}):
                    self.assertNotIn("recent", adapter.probe())


if __name__ == "__main__":
    unittest.main()
