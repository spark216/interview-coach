from __future__ import annotations

import array
import io
import json
import sys
import tempfile
import threading
import unittest
import wave
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from interview_data_factory.asr_context_transport import CONTEXT_VERSION, encode_context_header
from interview_data_factory.asr_service import create_server


class Engine:
    def __init__(self, root):
        self.root, self.workers, self.calls = root, {}, []

    def transcribe(self, **request):
        self.calls.append(request)
        context = request.get('context')
        value = {'status': 'ok', 'text': 'I used Kubernetes.', 'request_id': request['request_id'],
                 'segment_id': request['segment_id']}
        if context:
            value.update(context_applied=True, context_hash=context['profile_hash'], context_version=CONTEXT_VERSION)
        value.update(getattr(self, "counters", {}))
        return value


class ContextASRServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.temp.name))
        self.server = create_server(self.engine, 0, supports_context=True, allow_path_requests=False)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.context = {'version': CONTEXT_VERSION, 'profile_hash': 'a' * 64,
            'hotwords': ['Kubernetes'], 'whisper_prompt': 'Kubernetes', 'language_policy': 'auto'}
        output = io.BytesIO()
        with wave.open(output, 'wb') as f:
            f.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
            f.writeframes(array.array('h', [1000] * 1600).tobytes())
        self.body = output.getvalue()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.temp.cleanup()

    def request(self, method, path, headers=None):
        conn = HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            conn.request(method, path, self.body if method == 'POST' else None, headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_capability_and_bound_context_reach_engine_without_resume(self):
        status, health = self.request('GET', '/health')
        self.assertEqual(health['capabilities']['asr_context'], CONTEXT_VERSION)
        status, result = self.request('POST', '/v1/transcribe/wav?segment_id=s&request_id=r',
            {'Content-Type': 'audio/wav', 'X-ASR-Context': encode_context_header(self.context)})
        self.assertEqual(status, 200)
        self.assertTrue(result['context_applied'])
        self.assertEqual(result['context_hash'], 'a' * 64)
        self.assertEqual(self.engine.calls[0]['context'], self.context)
        self.assertNotIn('resume_text', self.engine.calls[0]['context'])
        self.assertFalse(self.engine.calls[0]['audio_path'].exists())

    def test_malformed_context_never_invokes_engine_and_path_api_stays_disabled(self):
        status, result = self.request('POST', '/v1/transcribe/wav?segment_id=s',
            {'Content-Type': 'audio/wav', 'X-ASR-Context': 'bad-header'})
        self.assertEqual(status, 400)
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.request('POST', '/v1/transcribe')[0], 404)

    def test_recent_timing_reports_only_bounded_aggregates(self):
        self.assertNotIn("recent", self.request("GET", "/health")[1])
        for _ in range(2):
            self.request("POST", "/v1/transcribe/wav?segment_id=secret-id&request_id=test-request",
                         {"Content-Type": "audio/wav", "X-ASR-Context": encode_context_header(self.context)})
        status, health = self.request("GET", "/health")
        self.assertEqual(status, 200)
        recent = health["recent"]
        self.assertEqual(set(recent), {"samples", "failed", "fallbacks", "p50_ms", "p95_ms"})
        self.assertEqual(recent["samples"], 2)
        self.assertLessEqual(recent["p50_ms"], recent["p95_ms"])
        for private in ("secret-id", "test-request", "Kubernetes", self.context["profile_hash"]):
            self.assertNotIn(private, json.dumps(health))

    def test_recent_encoder_counters_are_bounded_and_keep_no_features(self):
        self.engine.counters = {"encoder_calls": 2, "encoder_reuses": 1, "feature_reuses": 1,
                                "language_reuses": 1, "features": "synthetic-do-not-copy"}
        for _ in range(2):
            self.request("POST", "/v1/transcribe/wav?segment_id=segment&request_id=request",
                         {"Content-Type": "audio/wav"})
        recent = self.request("GET", "/health")[1]["recent"]
        self.assertEqual((recent["encoder_calls"], recent["encoder_reuses"]), (4, 2))
        self.assertNotIn("features", recent)
        self.engine.counters["encoder_calls"] = -1
        self.request("POST", "/v1/transcribe/wav?segment_id=segment&request_id=request", {"Content-Type": "audio/wav"})
        self.assertNotIn("encoder_calls", self.request("GET", "/health")[1]["recent"])

    def test_legacy_server_explicitly_rejects_context(self):
        with create_server(self.engine, 0, supports_context=False) as legacy:
            thread = threading.Thread(target=legacy.handle_request, daemon=True)
            thread.start()
            conn = HTTPConnection('127.0.0.1', legacy.server_port, timeout=3)
            conn.request('POST', '/v1/transcribe/wav?segment_id=s', self.body,
                {'Content-Type': 'audio/wav', 'X-ASR-Context': encode_context_header(self.context)})
            response = conn.getresponse()
            self.assertEqual(response.status, 409)
            response.read()
            conn.close()
            thread.join(2)
        self.assertEqual(self.engine.calls, [])


if __name__ == '__main__':
    unittest.main()
