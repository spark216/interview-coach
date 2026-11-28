from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from services.api.model_adapters import LocalHTTPASRAdapter, ModelRegistry, ModelUnavailable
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
            validate_loopback_url("http://user:secret@127.0.0.1:9000", "TEST_MODEL_URL")
        self.assertEqual(
            validate_loopback_url("http://127.0.0.1:9000/", "TEST_MODEL_URL"),
            "http://127.0.0.1:9000",
        )


if __name__ == "__main__":
    unittest.main()
