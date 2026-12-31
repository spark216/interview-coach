import http.client
import json
import math
import struct
import tempfile
import threading
import unittest
import wave
import types
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch

from interview_data_factory.asr_router import ASRRouter, inspect_wav, language_evidence
from interview_data_factory.asr_service import MAX_WAV_BYTES, create_server, run_batch
from interview_data_factory.asr_workers import LocalFunASRAdapter, ModelSpec, ProcessWorker, build_workers, check_gpu, device_lease, model_identity
from interview_data_factory.common import read_jsonl, write_jsonl


def prediction(text, raw=None, confidence=None):
    return {"text": text, "raw_text": raw if raw is not None else text, "model_id": "test-double",
            "model_revision": "fixture-r1", "decoding_config": {"batch_size": 1}, "confidence": confidence}


class FakeWorker:
    process = None

    def __init__(self, value):
        self.value, self.calls = value, 0

    def predict(self, path):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value

    def close(self):
        pass


class RouterTests(unittest.TestCase):
    def test_rms_exact_at_full_scale_on_long_and_odd_inputs(self):
        path = self.root / "clip.wav"
        for values, repeats in (((-32768,), 480000), ((32767, -32768, 1, 0, -1), 10001),
                                ((0,), 1), ((1,), 16000)):
            with self.subTest(values=values):
                with wave.open(str(path), "wb") as handle:
                    handle.setparams((1, 2, 16000, 0, "NONE", ""))
                    handle.writeframes(struct.pack("<" + "h" * len(values), *values) * repeats)
                original = inspect_wav(path, vectorized=False)
                self.assertEqual(original["rms"], math.sqrt(sum(v*v for v in values) / len(values)) / 32768)
                self.assertEqual(inspect_wav(path), original)
                with patch.dict("sys.modules", numpy=None):
                    self.assertEqual(inspect_wav(path), original)

    def test_incomplete_final_frame_is_rejected_with_both_inspectors(self):
        path = self.root / "clip.wav"
        path.write_bytes(path.read_bytes()[:-1])
        for vectorized in (True, False):
            with self.assertRaisesRegex(ValueError, "Truncated"):
                inspect_wav(path, vectorized=vectorized)

    def test_pipeline_overlaps_models_without_losing_trace_rows(self):
        self.setUpPipelineEvents = (threading.Event(), threading.Event())
        para_started, second_sense = self.setUpPipelineEvents
        count = [0]
        sense_lock = threading.Lock()
        def sense_predict(path):
            with sense_lock:
                count[0] += 1
                if count[0] == 2:
                    second_sense.set()
                    self.assertTrue(para_started.wait(3))
                return prediction('这是中文回答', '<|zh|>这是中文回答')
        def para_predict(path):
            para_started.set()
            self.assertTrue(second_sense.wait(3))
            return prediction('这是中文回答')
        workers = {'sensevoice': MagicMock(predict=sense_predict),
                   'paraformer_hotword10': MagicMock(predict=para_predict)}
        router = ASRRouter(self.root, workers, self.root/'pipeline.jsonl', parallel_requests=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda i: router.transcribe(audio_path='clip.wav', segment_id=str(i)), range(2)))
        self.assertTrue(all(r['status']=='ok' and not r['worker_errors'] for r in results))
        self.assertEqual({r['segment_id'] for r in read_jsonl(self.root/'pipeline.jsonl')}, {'0','1'})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wav("clip.wav")

    def tearDown(self):
        self.temp.cleanup()

    def wav(self, name, seconds=1, value=1000):
        with wave.open(str(self.root / name), "wb") as handle:
            handle.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            handle.writeframes(int(value).to_bytes(2, "little", signed=True) * (16000 * seconds))

    def router(self, sense, para=None, debug=False):
        self.workers = {"sensevoice": FakeWorker(sense),
                        "paraformer_hotword10": FakeWorker(para or prediction("中文技术回答"))}
        return ASRRouter(self.root, self.workers, self.root / "trace.jsonl", debug=debug)

    def call(self, router, **kwargs):
        return router.transcribe(audio_path="clip.wav", segment_id="s1", **kwargs)

    def test_english_uses_sensevoice_once(self):
        example = "The query returns five sorted items"
        result = self.call(self.router(prediction(example, "<|en|>" + example)))
        self.assertEqual(result["route"], "sensevoice")
        self.assertEqual(self.workers["paraformer_hotword10"].calls, 0)
        self.assertFalse(result["fallback_used"])
        self.assertIsNone(result["confidence"])

    def test_chinese_and_mixed_use_hotword_worker(self):
        for text, expected in [("这是技术回答", "zh"), ("介绍 Transformer 的结构", "mixed")]:
            result = self.call(self.router(prediction(text, "<|zh|>" + text)))
            self.assertEqual(result["route"], "paraformer_hotword10")
            self.assertEqual(result["language_guess"], expected)
            self.assertEqual(len(result["candidates"]), 2)

    def test_missing_lid_and_short_english_trigger_dual_review(self):
        for raw in ["one two three", "<|en|>hello"]:
            result = self.call(self.router(prediction(raw.replace("<|en|>", ""), raw)))
            self.assertTrue(result["fallback_used"])
            self.assertTrue(result["needs_review"])
            self.assertEqual(len(result["candidates"]), 2)

    def test_low_model_score_uses_dual_review(self):
        result = self.call(self.router(prediction("one two three", "<|en|>one two three", 0.2)))
        self.assertEqual(result["fallback_reason"], "low_model_score")
        self.assertEqual(len(result["candidates"]), 2)

    def test_non_supported_language_needs_review(self):
        result = self.call(self.router(prediction("テスト", "<|ja|>テスト")))
        self.assertEqual(result["language_guess"], "unknown")
        self.assertTrue(result["needs_review"])

    def test_silence_does_not_start_workers(self):
        self.wav("clip.wav", value=0)
        result = self.call(self.router(prediction("hallucinated term")))
        self.assertEqual(result["status"], "silence")
        self.assertEqual(sum(w.calls for w in self.workers.values()), 0)

    def test_long_segment_rejected_without_gpu(self):
        self.wav("clip.wav", seconds=31)
        router = self.router(prediction("unused"))
        with self.assertRaisesRegex(ValueError, "long segment"):
            self.call(router)
        self.assertEqual(sum(w.calls for w in self.workers.values()), 0)

    def test_hint_forbidden_in_production_and_audited_in_debug(self):
        router = self.router(prediction("one two three", "<|en|>one two three"))
        with self.assertRaises(ValueError):
            self.call(router, language_hint="zh")
        router.debug = True
        result = self.call(router, language_hint="zh")
        self.assertEqual(result["route"], "paraformer_hotword10")
        self.assertEqual(result["language_hint"], "zh")

    def test_failures_are_not_silently_overwritten(self):
        result = self.call(self.router(RuntimeError("sensitive-library-message")))
        self.assertTrue(result["fallback_used"])
        self.assertEqual(result["route"], "paraformer_hotword10")
        self.assertNotIn("sensitive-library-message", json.dumps(result))
        result = self.call(self.router(RuntimeError(), RuntimeError()))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["text"], "")

    def test_empty_paraformer_falls_back_and_preserves_both(self):
        result = self.call(self.router(prediction("这是中文回答", "<|zh|>这是中文回答"), prediction("")))
        self.assertEqual(result["route"], "sensevoice")
        self.assertEqual(result["fallback_reason"], "paraformer_failed_or_empty")
        self.assertEqual(result["candidates"][1]["raw_text"], "")

    def test_hotword_candidate_is_not_ranked_by_term_hits(self):
        result = self.call(self.router(prediction("one two three", "<|en|>one two three"), prediction("LoRA Transformer")))
        self.assertEqual(result["text"], "one two three")
        self.assertEqual(self.workers["paraformer_hotword10"].calls, 0)

    def test_trace_raw_outputs_hash_and_offsets(self):
        raw = "<|zh|><|NEUTRAL|>使用 Transformer 模型"
        result = self.call(self.router(prediction("使用 Transformer 模型", raw)), start_ms=12000, end_ms=13000)
        stored = read_jsonl(self.root / "trace.jsonl")[-1]
        self.assertEqual(stored["candidates"][0]["raw_text"], raw)
        self.assertEqual(stored["start_ms"], 12000)
        self.assertEqual(len(stored["audio_sha256"]), 64)
        self.assertEqual(stored["request_id"], result["request_id"])

    def test_paths_format_and_timestamps(self):
        router = self.router(prediction("unused"))
        for path in ["https://invalid/audio.wav", "../outside.wav"]:
            with self.assertRaises(ValueError):
                router.transcribe(audio_path=path, segment_id="s1")
        for kwargs in [{"start_ms": True}, {"end_ms": 2000}, {"end_ms": False}, {"request_id": {}}]:
            with self.assertRaises(ValueError):
                self.call(router, **kwargs)

    def test_http_api_and_browser_rejection(self):
        router = self.router(prediction("one two three", "<|en|>one two three"))
        server = create_server(router, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request("POST", "/v1/transcribe", json.dumps({"audio_path": "clip.wav", "segment_id": "http"}), {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["route"], "sensevoice")
            conn.request("GET", "/health", headers={"Origin": "https://untrusted.invalid"})
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            (self.root / "broken.wav").write_bytes(b"not-a-wave-file")
            conn.request("POST", "/v1/transcribe", json.dumps({"audio_path": "broken.wav", "segment_id": "bad"}), {"Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 400)
            response.read()
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_http_wav_upload_validates_and_removes_temporary_audio(self):
        router = self.router(prediction("使用 Transformer 模型", "<|zh|>使用 Transformer 模型"))
        audio = (self.root / "clip.wav").read_bytes()
        server = create_server(router, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def upload(query, body=audio, **headers):
            path = "/v1/transcribe/wav?" + query
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("POST", path, body, {"Content-Type": "audio/wav", **headers})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        try:
            code, reply = upload("segment_id=browser&request_id=req&start_ms=7000&end_ms=8000")
            self.assertEqual((code, reply["segment_id"], reply["request_id"], reply["start_ms"], reply["end_ms"]),
                             (200, "browser", "req", 7000, 8000))
            self.assertEqual((reply["language_guess"], reply["route"]), ("mixed", "paraformer_hotword10"))
            for query in ("segment_id=demo&language_hint=en", "segment_id=demo&audio_path=other.wav",
                          "segment_id=a&segment_id=b", "segment_id=demo&start_ms=-1", "request_id=req"):
                self.assertEqual(upload(query), (400, {"error": "invalid_wav_request"}))
            self.assertEqual(upload("segment_id=broken", b"not a wave")[0], 400)
            self.assertEqual(upload("segment_id=oversize", b"", **{"Content-Length": str(MAX_WAV_BYTES + 1)})[0], 413)
            self.assertEqual(upload("segment_id=format", b"", **{"Content-Type": "audio/webm"})[0], 415)
            self.assertEqual(upload("segment_id=browser", b"", Origin="http://localhost:3000")[0], 403)
            self.assertEqual(len(read_jsonl(router.trace_path)), 1)
            self.assertEqual(list((self.root / ".runtime/asr_uploads").iterdir()), [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_batch_does_not_pass_reference_language_hint(self):
        router = self.router(prediction("one two three", "<|en|>one two three"))
        records = [{"split": "dev", "segment_id": "s1", "clip_path": "clip.wav", "start_ms": 0,
                    "end_ms": 1000, "language_guess": "zh", "reference_text": "do not route by gold"}]
        write_jsonl(self.root / "manifest.jsonl", records)
        result = run_batch(router, self.root / "manifest.jsonl", self.root / "predictions.jsonl")
        self.assertEqual(result["failed"], 0)
        self.assertEqual(read_jsonl(self.root / "predictions.jsonl")[0]["route"], "sensevoice")
        records[0]["split"] = "test"
        write_jsonl(self.root / "test.jsonl", records)
        with self.assertRaises(ValueError):
            run_batch(router, self.root / "test.jsonl", self.root / "test-predictions.jsonl")


class WorkerTests(unittest.TestCase):
    def test_adapter_lazy_reuse_local_paths_and_raw_sensevoice_tags(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root / "models" / "sense"
            snapshot.mkdir(parents=True)
            (snapshot / "model.pt").write_bytes(b"fixture")
            constructor = MagicMock()
            constructor.return_value.generate.return_value = [{"text": "<|en|>one two three"}]
            modules = {"funasr": types.SimpleNamespace(AutoModel=constructor),
                "funasr.utils.postprocess_utils": types.SimpleNamespace(rich_transcription_postprocess=lambda t: t.replace("<|en|>", ""))}
            adapter = LocalFunASRAdapter(root, ModelSpec("sensevoice", "iic/SenseVoiceSmall", "models/sense", "cpu"))
            self.assertIsNone(adapter.model)
            with patch.dict("sys.modules", modules), patch.dict(os.environ), \
                 patch("interview_data_factory.asr_workers.configure_determinism"), \
                 patch("interview_data_factory.asr_workers.validate_server_environment"), \
                 patch("interview_data_factory.asr_workers.importlib.metadata.version", return_value="fixture"):
                first = adapter.predict(root / "clip.wav")
                second = adapter.predict(root / "clip.wav")
                self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")
            constructor.assert_called_once()
            self.assertFalse(constructor.call_args.kwargs["trust_remote_code"])
            self.assertEqual(Path(constructor.call_args.kwargs["model"]), snapshot.resolve())
            self.assertEqual(first["raw_text"], "<|en|>one two three")
            self.assertEqual(first["text"], "one two three")
            self.assertTrue(first["cold_start"])
            self.assertFalse(second["cold_start"])
            self.assertEqual(first["decoding_config"]["language"], "auto")

    def test_paraformer_hotword_modes_preserve_historical_input_without_claiming_weight(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root / "models" / "para"
            snapshot.mkdir(parents=True)
            (snapshot / "model.pt").write_bytes(b"fixture")
            (root / "terms").mkdir()
            (root / "terms/core_cs_ai_v1.json").write_text(json.dumps({"terms": [{"canonical": "LoRA", "aliases": ["LoRA", "LOW RANK", "GPU"]}]}))
            constructor = MagicMock()
            constructor.return_value.generate.return_value = [{"text": "使用 LoRA"}]
            for mode, expected_mode, expected_input in (
                (None, "legacy_10_literal", "LoRA 10.0 GPU 10.0"),
                ("terms_only", "terms_only", "LoRA GPU"),
                ("disabled", "disabled", None),
            ):
                with self.subTest(mode=mode):
                    adapter = LocalFunASRAdapter(root, ModelSpec("paraformer_hotword10", "para", "models/para", "cpu", mode))
                    with patch.dict("sys.modules", {"funasr": types.SimpleNamespace(AutoModel=constructor)}), patch.dict(os.environ), \
                         patch("interview_data_factory.asr_workers.configure_determinism"), \
                         patch("interview_data_factory.asr_workers.validate_server_environment"), \
                         patch("interview_data_factory.asr_workers.importlib.metadata.version", return_value="fixture"):
                        result = adapter.predict(root / "clip.wav")
                    kwargs = constructor.return_value.generate.call_args.kwargs
                    self.assertEqual(kwargs.get("hotword"), expected_input)
                    self.assertEqual(result["decoding_config"]["hotword_mode"], expected_mode)
                    self.assertIsNone(result["decoding_config"]["hotword_weight"])
                    if expected_input is None:
                        self.assertNotIn("hotword", kwargs)
                        self.assertIsNone(result["decoding_config"]["hotword_sha256"])
                    else:
                        self.assertEqual(len(result["decoding_config"]["hotword_sha256"]), 64)

    def test_gpu_admission_five_samples_and_reject_busy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gpu.jsonl"
            with patch("interview_data_factory.asr_workers.gpu_snapshot", return_value={"free_ratio": 0.4}) as snapshot:
                check_gpu("fixture", path, interval_s=0)
                self.assertEqual(snapshot.call_count, 5)
                self.assertEqual(len(read_jsonl(path)), 5)
            with patch("interview_data_factory.asr_workers.gpu_snapshot",
                       side_effect=[{"free_ratio": r} for r in (0.5, 0.49, 0.5, 0.5, 0.5)]) as snapshot:
                with self.assertRaisesRegex(RuntimeError, "50%"):
                    check_gpu("fixture", path, interval_s=0, min_free_ratio=0.5)
                self.assertEqual(snapshot.call_count, 5)
                self.assertEqual(len(read_jsonl(path)), 10)

    def test_identity_and_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "model.pt").write_bytes(b"fixture-not-a-real-model")
            before = model_identity(root)
            (root / "config.yaml").write_text("test")
            after = model_identity(root)
            self.assertEqual(before["weights_sha256"], after["weights_sha256"])
            self.assertNotEqual(before["snapshot_sha256"], after["snapshot_sha256"])
            with device_lease(root / "lease.lock"):
                with self.assertRaises(OSError):
                    with device_lease(root / "lease.lock"):
                        self.fail("duplicate device lease")

    def test_process_worker_is_lazy_and_failure_cleans_up(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = ProcessWorker(Path(directory), ModelSpec("sensevoice", "iic/SenseVoiceSmall", "missing", "cpu"), timeout_s=10)
            self.assertIsNone(worker.process)
            with self.assertRaises(RuntimeError):
                worker.predict(Path(directory) / "data" / "clip.wav")
            self.assertIsNone(worker.process)
            self.assertIsNone(worker.connection)

    def test_timeout_kills_worker_before_next_request(self):
        worker = ProcessWorker(Path.cwd(), ModelSpec("sensevoice", "iic/SenseVoiceSmall", "missing", "cpu"), timeout_s=0.001)
        process, connection = MagicMock(), MagicMock()
        connection.poll.return_value = False
        worker.process, worker.connection = process, connection
        with self.assertRaises(TimeoutError):
            worker.predict(Path.cwd() / "data" / "clip.wav")
        process.terminate.assert_called_once()
        self.assertIsNone(worker.process)


if __name__ == "__main__":
    unittest.main()
