"""Loopback integration with synthetic PCM. No model files, microphones or network downloads."""
from __future__ import annotations

import io
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from interview_data_factory.asr_service import create_server
from interview_data_factory.local_sensevoice import ENGINE_VERSION, SenseVoiceDecoder, load_decoder, make_engine
from scripts.asr_fleurs_eval import _orders, evaluate, normalize, paired_frontends, samples
from services.api.main import create_app
from services.api.model_adapters import ASRIntegrationError, LocalHTTPASRAdapter, ModelRegistry
from services.api.settings import Settings


def tone(seconds=1, level=500):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(level.to_bytes(2, "little") * (seconds * 16000))
    return buffer.getvalue()


class SenseVoiceTests(unittest.TestCase):
    def test_decoder_fresh_stream_per_clip_and_no_hints(self):
        model = Mock()
        streams = [Mock(result=SimpleNamespace(text=text, lang=lang)) for text, lang in
                   [("样例", "<|zh|>"), ("sample", "en")]]
        model.create_stream.side_effect = streams
        decoder = SenseVoiceDecoder(model)
        with patch("interview_data_factory.local_sensevoice.read_pcm", return_value=b"pcm"):
            for stream, expected in zip(streams, ("zh", "en")):
                result = decoder.decode(Path("dummy.wav"))
                self.assertEqual(result["language"], expected)
                self.assertEqual(result["text"], stream.result.text)
                stream.accept_waveform.assert_called_once_with(16000, b"pcm")
            for hints in ({"prompt": "word"}, {"language": "zh"}, {"hotwords": ("test",)}):
                with self.assertRaises(ValueError):
                    decoder.decode(Path("dummy.wav"), **hints)
        self.assertEqual(model.create_stream.call_count, 2)

    def test_bad_snapshot_rejected_before_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("model.int8.onnx", "tokens.txt"):
                (root / name).write_bytes(b"sample")
            with self.assertRaisesRegex(ValueError, "incompatible"):
                load_decoder(root)

    def test_only_known_versions_and_no_remote_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for url in ("https://example.invalid", "http://192.0.2.1", "http://127.0.0.1/models"):
                with self.assertRaises(ValueError):
                    ModelRegistry(Settings(Path(tmp), "test", sensevoice_url=url))
            adapter = LocalHTTPASRAdapter("http://127.0.0.1:8770", Path(tmp), expected="sensevoice")
            for version in ("other", "faster-whisper-cuda-float16-context-v2", None):
                with patch.object(adapter, "_health", return_value={"router_version": version}):
                    probe = adapter.probe()
                    self.assertFalse(probe["ready"])
                    self.assertNotIn("version", probe)

    def test_single_engine_cannot_fall_back_from_requested_sensevoice(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = ModelRegistry(Settings(Path(tmp), "test", asr_url="http://127.0.0.1:8769"))
            with self.assertRaises(ASRIntegrationError) as raised:
                registry.draft_adapter("sensevoice", with_context=False, retry_id=None)
            self.assertEqual(raised.exception.code, "asr_engine_unavailable")
            self.assertIs(registry.draft_adapter(None, with_context=False, retry_id=None), registry.asr)


class SpeechEvaluationTests(unittest.TestCase):
    def test_balanced_orders_are_repeatable_within_each_block(self):
        orders = _orders(41)
        repeated = _orders(41)
        for _ in range(2):
            block = [next(orders) for _ in range(6)]
            self.assertEqual(block, [next(repeated) for _ in range(6)])
            self.assertEqual(len(set(block)), 6)
            self.assertTrue(all(set(order) == {"reference", "vectorized", "prefix"} for order in block))

    def test_paired_reports_cluster_sentences_keep_failures_and_never_export_text(self):
        def result(text, status="ok"):
            return dict(text=text, status=status, raw_text=text, context_decision="test",
                        language_guess="zh", rms=.2, audio_sha256="private_digest")
        engines = {name: Mock() for name in ("reference", "vectorized", "prefix")}
        for name, engine in engines.items():
            engine.transcribe.side_effect = [
                result("warmup"), result("ONE"), result("one" if name == "prefix" else "ONE"),
                result("", "failed") if name == "prefix" else result("two")]
        with tempfile.TemporaryDirectory() as tmp:
            data = [("one", tone()), ("ONE!", tone()), ("two", tone())]
            report = paired_frontends(engines, data, Path(tmp), SimpleNamespace(convert=lambda s: s),
                                      seed=41, draws=50)
        self.assertEqual((report["samples"], report["sentence_clusters"], report["reference_chars"]), (3, 2, 9))
        self.assertFalse(report["outputs_match"])
        self.assertFalse(report["passed"])
        self.assertFalse(report["complete"])
        trial = report["arms"]["prefix"]
        self.assertEqual((trial["with_failed_parts"], trial["different_recordings"]), (1, 2))
        self.assertEqual(trial["cer"], 1/3)
        self.assertEqual(trial["deletions"], 3)
        self.assertNotIn("private_digest", str(report))
        self.assertNotIn("ONE", str(report))
        for engine in engines.values():
            self.assertEqual(engine.transcribe.call_count, 4)
            for call in engine.transcribe.call_args_list:
                self.assertEqual(set(call.kwargs), {"audio_path", "segment_id"})

    def test_pinned_split_and_character_normalization(self):
        converter = SimpleNamespace(convert=lambda s: s.replace("語", "语"))
        self.assertEqual(normalize("語 音 ＡＳＲ，２！", converter), "语音asr2")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "test.tsv").write_text("different split", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "test.tsv"):
                list(samples(folder, 1))

    def test_gate_and_failed_predictions_stay_in_cer(self):
        model = Mock()
        model.transcribe.side_effect = [
            {"status": "ok", "text": "正常"},
            {"status": "silence", "text": ""},
            {"status": "failed", "text": "failure"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            data = [("正常。", tone()), ("静", tone()), ("测试", tone())]
            score = evaluate(model, data, Path(tmp), SimpleNamespace(convert=lambda s: s))
        self.assertEqual(score, {"samples": 3, "reference_chars": 5, "errors": 3, "cer_percent": 60.0,
                                 "exact": 1, "empty": 2, "with_failed_parts": 1})
        for call in model.transcribe.call_args_list:
            self.assertEqual(set(call.kwargs), {"audio_path", "segment_id"})


class DualEngineRouteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.decoder = Mock(model_id="synthetic", revision="test")
        self.decoder.decode.return_value = {"text": "样例", "language": "zh"}
        engine = make_engine(root / "model", self.decoder)
        engine.speech_gate = lambda _: True
        server = create_server(engine, 0, engine_version=ENGINE_VERSION, max_waiting=1, allow_path_requests=False)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .025}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # Intentionally point both routes at one service. A Whisper response must
        # be rejected even if the underlying HTTP exchange succeeds.
        url = f"http://127.0.0.1:{server.server_port}"
        self.settings = Settings(root / "runtime", "test", asr_url=url, sensevoice_url=url, content_profile="demo")
        self.client = TestClient(create_app(self.settings), base_url="http://127.0.0.1",
                                 headers={"X-Interview-Token": "test"})
        self.addCleanup(self.client.close)

    def post(self, audio, *, path="/api/asr/draft", **data):
        return self.client.post(path, data=data, files={"file": ("sample.wav", audio, "audio/wav")})

    def test_default_version_and_silence_gate(self):
        first = self.post(tone()).json()
        self.assertEqual((first["engine"], first["engine_version"], first["text"]), ("sensevoice", ENGINE_VERSION, "样例"))
        silent = self.post(tone(level=0), engine="sensevoice").json()
        self.assertEqual((silent["status"], silent["text"]), ("silence", ""))
        self.decoder.decode.assert_called_once()
        state = self.client.get("/api/models/status").json()["capabilities"]
        self.assertEqual(state[0]["status"], "unavailable")
        self.assertEqual((state[1]["version"], state[1]["recent"]["samples"]), (ENGINE_VERSION, 2))
        self.assertFalse(any(self.settings.runtime_dir.rglob("*.wav")))

    def test_prompts_unknown_routes_and_mismatched_responses(self):
        response = self.post(tone(), engine="sensevoice", context_id="not-applicable")
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "asr_context_unsupported"))
        self.assertEqual(self.post(tone(), engine="other").status_code, 422)
        self.decoder.decode.assert_not_called()
        mismatch = self.post(tone(), engine="whisper")
        self.assertEqual((mismatch.status_code, mismatch.json()["error"]["code"]), (502, "asr_engine_mismatch"))
        self.assertNotIn("样例", mismatch.text)

    def test_long_answer_and_engine_bound_retry(self):
        data = tone(31)
        result = self.post(data, path="/api/asr/draft?segmented=true", engine="sensevoice").json()
        self.assertEqual(result["engine_version"], ENGINE_VERSION)
        self.assertEqual(len(result["segments"]), 2)
        segment = result["segments"][1]
        path = f"/api/asr/draft/segments/{segment['segment_id']}/retry"
        wrong = self.post(data, path=path, engine="whisper")
        self.assertEqual(wrong.json()["error"]["code"], "asr_segment_mismatch")
        for params in ({}, {"engine": "sensevoice"}):
            recovered = self.post(data, path=path, **params).json()
            self.assertEqual(recovered["engine"], "sensevoice")
            self.assertEqual(recovered["engine_version"], ENGINE_VERSION)
            self.assertEqual(recovered["segment_id"], segment["segment_id"])
            self.assertEqual(recovered["text"], segment["text"])
