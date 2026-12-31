"""Local model contracts exercised without a GPU, optional ML imports or user data."""
from __future__ import annotations

import json
import tempfile
import unittest
import wave
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from interview_data_factory.local_whisper import (
    DecodeSettings, FasterWhisperDecoder, RequestEncoder, ScopedFeatures, has_speech, load_decoder,
    make_engine, snapshot_revision,
)
from scripts.asr_context_audio import bind_audio, sha
from scripts.asr_context_eval import prepare, read_jsonl, stable_hash, write_json, write_jsonl
from scripts.asr_compare_runs import compare
from scripts.asr_whisper_eval import load_jobs, run_job
from scripts.asr_whisper_service import cpu_threads
from scripts.synthetic_context_config import example_config


def synthetic_wav(path):
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x01" * 3200)


class RequestEncoderTests(unittest.TestCase):
    @staticmethod
    def features(payload=b"abcd", shape=(1, 4), dtype="|u1"):
        return SimpleNamespace(shape=shape, nbytes=len(payload), dtype=SimpleNamespace(str=dtype),
                               tobytes=lambda order: bytes(payload))

    def test_reuse_requires_identical_bytes_dtype_and_dimensions(self):
        encoder = RequestEncoder(True)
        compute = MagicMock(side_effect=lambda feat: object())
        for difference in [self.features(b"abce"), self.features(shape=(2, 2)), self.features(dtype="|i1")]:
            with encoder.scope() as state:
                ref = encoder.encode(self.features(), compute)
                self.assertIsNot(ref, encoder.encode(difference, compute))
                self.assertIs(ref, encoder.encode(self.features(), compute))
                self.assertEqual(state.counts(), {"encoder_calls": 2, "encoder_reuses": 1,
                                                  "feature_reuses": 0, "language_reuses": 0})
            self.assertFalse(state.windows)

    def test_disabled_missing_and_oversize_scopes_bypass_reuse(self):
        compute = MagicMock(side_effect=lambda feat: object())
        encoder = RequestEncoder(False)
        with encoder.scope() as state:
            self.assertIsNot(encoder.encode(self.features(), compute), encoder.encode(self.features(), compute))
            self.assertFalse(state.windows)
        encoder = RequestEncoder(True)
        self.assertIsNot(encoder.encode(self.features(), compute), encoder.encode(self.features(), compute))
        with encoder.scope() as state:
            large = self.features()
            large.nbytes = 2 * 1024 * 1024 + 1
            large.tobytes = MagicMock(side_effect=AssertionError("large input was serialized"))
            encoder.encode(large, compute)
            for value in range(4):
                encoder.encode(self.features(bytes([value])), compute)
            self.assertEqual(len(state.windows), 2)
            self.assertEqual(state.calls, 5)
        with self.assertRaises(ValueError):
            DecodeSettings(reuse_encoder=1)

    def test_error_drops_windows_and_nested_calls_restore_outer_scope(self):
        encoder = RequestEncoder(True)
        compute = MagicMock(side_effect=lambda feat: object())
        with encoder.scope():
            original = encoder.encode(self.features(), compute)
            with self.assertRaises(RuntimeError), encoder.scope() as inner:
                self.assertIsNot(original, encoder.encode(self.features(), compute))
                raise RuntimeError("synthetic decode failure")
            self.assertEqual(inner.windows, {})
            self.assertIs(original, encoder.encode(self.features(), compute))
        with encoder.scope():
            self.assertIsNot(original, encoder.encode(self.features(), compute))

    def test_overlapping_threads_do_not_share_encoder_outputs(self):
        encoder, barrier = RequestEncoder(True), threading.Barrier(2, timeout=5)
        def transcribe(_index):
            with encoder.scope() as state:
                first = encoder.encode(self.features(), lambda _: object())
                barrier.wait()
                self.assertIs(first, encoder.encode(self.features(), lambda _: object()))
                self.assertEqual((state.calls, state.hits), (1, 1))
                return first
        with ThreadPoolExecutor(max_workers=2) as clients:
            a, b = clients.map(transcribe, (0, 1))
        self.assertIsNot(a, b)

    def test_frontend_returns_separate_outputs_and_bypasses_nondefault_arguments(self):
        encoder = RequestEncoder(True)
        native = MagicMock(side_effect=lambda *a, **kw: [1, [2]])
        native.hop_length = 160
        wrapped = ScopedFeatures(native, encoder)
        self.assertEqual(wrapped.hop_length, 160)
        with encoder.scope() as state:
            audio = self.features()
            wrapped(audio)[1].clear()
            second = wrapped(audio, chunk_length=None)
            self.assertEqual(second, [1, [2]])
            second.append(42)
            self.assertEqual(wrapped(audio), [1, [2]])
            wrapped(audio, padding=0)
            wrapped(self.features(b"efgh"))
            self.assertEqual((native.call_count, state.feature_hits), (3, 2))
            detect = MagicMock(return_value=("en", .8, [("en", .8)]))
            language = encoder.transform("language", audio, detect)
            language[2].clear()
            self.assertEqual(encoder.transform("language", audio, detect)[2], [("en", .8)])
            self.assertEqual((detect.call_count, state.language_hits), (1, 1))
            self.assertEqual(len(state.frontend), 2)
        self.assertEqual(state.frontend, {})
        with self.assertRaises(ValueError):
            DecodeSettings(reuse_frontend=True)


class SpeechProbeTests(unittest.TestCase):
    class Scores(list):
        @property
        def shape(self):
            return (len(self),)

    def run_gate(self, scores, *, full, seconds=4, probe=True, version="1.2.1"):
        audio = bytearray(b"X" * (seconds * 16000))
        def predict(prefix):
            self.assertEqual(len(prefix), 49 * 512)
            prefix[-64:] = bytes(64)  # Simulate Silero's in-place context update.
            if isinstance(scores, Exception):
                raise scores
            return self.Scores(scores)
        model = MagicMock(side_effect=predict)
        detector = MagicMock(return_value=[{}] if full else [])
        vad = SimpleNamespace(get_vad_model=lambda: model, get_speech_timestamps=detector,
                              VadOptions=MagicMock(return_value="original"))
        module = SimpleNamespace(vad=vad, __version__=version)
        with patch.dict("sys.modules", faster_whisper=module), patch(
                "interview_data_factory.local_whisper.read_pcm", return_value=audio):
            result = has_speech(Path("synthetic.wav"), probe=probe)
        self.assertEqual(audio, bytearray(b"X" * (seconds * 16000)))
        if detector.called:
            detector.assert_called_once_with(audio, "original")
            vad.VadOptions.assert_called_once_with(min_speech_duration_ms=100)
        return result, model.call_count, detector.call_count

    def test_only_sustained_evidence_accepts_a_prefix(self):
        self.assertEqual(self.run_gate([0]*43 + [.9]*5 + [0], full=True), (True, 1, 0))
        for scores in ([0]*44 + [.9]*5, [.9]*4 + [0] + [.9]*4 + [0]*40,
                       [.84]*49, [0]*49, [float("nan")]*49, [1]*48, RuntimeError("probe")):
            for full in (True, False):
                self.assertEqual(self.run_gate(scores, full=full), (full, 1, 1))

    def test_short_clips_other_runtimes_and_reference_gate_bypass_probe(self):
        for options in ({"seconds": 3}, {"version": "other"}, {"probe": False}):
            self.assertEqual(self.run_gate([1]*49, full=False, **options), (False, 0, 1))
        with self.assertRaises(ValueError):
            DecodeSettings(audio_frontend="other")


class LocalWhisperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sample = self.root / "sample.wav"
        synthetic_wav(self.sample)
        self.model = MagicMock()
        self.model.hf_tokenizer.encode.return_value.ids = [1, 2]
        self.settings = DecodeSettings("cuda", "float16", speech_gate=False)
        self.decoder = FasterWhisperDecoder(self.model, "revision", self.settings)

    def test_settings_reject_unsupported_devices_precisions_and_beams(self):
        for args in [("cuda", "int8"), ("cpu", "float16"), ("auto", "int8"),
                     ("cpu", "int8", True), ("cpu", "int8", 0), ("cuda", "float16", 11)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                DecodeSettings(*args)

    def test_cpu_threads_are_explicit_and_isolated_from_cuda(self):
        self.assertEqual(DecodeSettings().describe()["cpu_threads"], 4)
        for invalid in (True, None, 0, -1, 2.5, 65):
            with self.subTest(threads=invalid), self.assertRaises(ValueError):
                DecodeSettings(cpu_threads=invalid)
        with self.assertRaises(ValueError):
            DecodeSettings("cuda", "float16", cpu_threads=6)
        with patch.dict("os.environ", RETEST_WHISPER_CPU_THREADS="6"):
            self.assertEqual(cpu_threads("cpu", None), 6)
            self.assertEqual(cpu_threads("cpu", 2), 2)
            self.assertEqual(cpu_threads("cuda", None), 4)
        with patch.dict("os.environ", RETEST_WHISPER_CPU_THREADS="bad"):
            with self.assertRaisesRegex(ValueError, "RETEST_WHISPER_CPU_THREADS"):
                cpu_threads("cpu", None)
            self.assertEqual(cpu_threads("cuda", None), 4)

    @patch("interview_data_factory.local_whisper.snapshot_revision", return_value="local")
    def test_cpu_threads_reach_the_single_offline_worker(self, _revision):
        built = MagicMock()

        class StubWhisper:
            def __init__(self, *args, **kwargs):
                built(*args, **kwargs)

        modules = {"ctranslate2": SimpleNamespace(get_supported_compute_types=lambda device: {"int8"}),
                   "faster_whisper": SimpleNamespace(WhisperModel=StubWhisper)}
        with patch.dict("sys.modules", modules), patch.dict("os.environ"):
            load_decoder(self.root, DecodeSettings(cpu_threads=6))
        built.assert_called_once_with(str(self.root.resolve()), device="cpu", compute_type="int8",
                                      cpu_threads=6, num_workers=1, local_files_only=True)

    @patch("interview_data_factory.local_whisper.read_pcm")
    def test_paired_inference_reuses_encoding_but_does_not_reuse_text(self, _pcm):
        encoder = RequestEncoder(True)
        decoder = FasterWhisperDecoder(self.model, "test", DecodeSettings(speech_gate=False, reuse_encoder=True), encoder)
        engine = make_engine(self.root, decoder)
        compute = MagicMock(side_effect=lambda _: object())
        def transcribe(*_, **kwargs):
            encoder.encode(RequestEncoderTests.features(), compute)
            text = "corrected" if kwargs["initial_prompt"] else "original"
            return [SimpleNamespace(text=text)], SimpleNamespace(language="en")
        self.model.transcribe.side_effect = transcribe
        context = {"version": "resume-context-v1", "profile_hash": "a"*64,
                   "language_policy": "auto", "hotwords": ["Git"], "whisper_prompt": "Git"}
        for _ in range(2):
            result = engine.transcribe(audio_path=self.sample, segment_id="repeat", context=context)
            self.assertTrue(result["context_decode_performed"])
            self.assertEqual((result["encoder_calls"], result["encoder_reuses"]), (1, 1))
            self.assertEqual(result["text"], "original")
        self.assertEqual(compute.call_count, 2)
        self.assertEqual(self.model.transcribe.call_count, 4)

    def test_snapshot_hash_binds_tokenizer_and_never_downloads_missing_files(self):
        for name in ("model.bin", "config.json", "vocabulary.txt"):
            (self.root / name).write_bytes(b"test")
        with self.assertRaisesRegex(ValueError, "tokenizer"):
            snapshot_revision(self.root)
        (self.root / "tokenizer.json").write_bytes(b"version1")
        first = snapshot_revision(self.root)
        (self.root / "tokenizer.json").write_bytes(b"version2")
        self.assertNotEqual(snapshot_revision(self.root), first)

    @patch("interview_data_factory.local_whisper.read_pcm")
    def test_decode_uses_pcm_and_resets_prompt_and_language_on_each_call(self, pcm):
        def transcribe(*_, **kwargs):
            def parts():
                yield SimpleNamespace(text=" Test ")
                yield SimpleNamespace(text=" answer ")
            return parts(), SimpleNamespace(language="en")

        self.model.transcribe.side_effect = transcribe
        self.assertEqual(self.decoder.decode(self.sample, language="en", prompt="MySQL")["text"], "Test answer")
        self.decoder.decode(self.sample)
        first, second = self.model.transcribe.call_args_list
        self.assertIs(first.args[0], pcm.return_value)
        self.assertEqual((first.kwargs["initial_prompt"], first.kwargs["language"]), ("MySQL", "en"))
        self.assertIsNone(second.kwargs["initial_prompt"])
        self.assertIsNone(second.kwargs["language"])
        self.assertFalse(second.kwargs["condition_on_previous_text"])
        self.assertFalse(second.kwargs["vad_filter"])

    @patch("interview_data_factory.local_whisper.read_pcm")
    def test_long_tokenized_prompt_keeps_the_unbiased_draft(self, _pcm):
        self.model.transcribe.return_value = ([SimpleNamespace(text="one")], SimpleNamespace(language="en"))
        self.model.hf_tokenizer.encode.return_value.ids = list(range(193))
        context = {"version": "resume-context-v1", "profile_hash": "a"*64,
                   "language_policy": "auto", "hotwords": ["Git"], "whisper_prompt": "Git"}
        result = make_engine(self.root, self.decoder).transcribe(
            audio_path=self.sample, segment_id="x", context=context)
        self.assertEqual(result["context_decision"], "context_decode_failed_keep_unbiased")
        self.assertEqual(result["text"], "one")
        self.model.transcribe.assert_called_once()


class PairedRunTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.left, self.right = (Path(temp.name) / subdir for subdir in ('left', 'right'))
        for folder in (self.left, self.right):
            folder.mkdir()
            config = {'device': 'cpu', 'reuse_encoder': folder == self.right, 'beam_size': 5}
            run = {'model_revision': 'example', 'config': config, 'seed': 41, 'reference_accessed': False,
                   'decoding_hash': stable_hash(config), 'rows': 2, 'statuses': {'ok': 2}, 'decisions': {'same': 2}}
            write_json(folder / 'run.json', run)
            self.rows = [{'model_id': 'demo', 'model_revision': 'example', 'case_id': 'synthetic-case',
                          'arm': arm, 'text': 'SYNTHETIC_DO_NOT_PRINT', 'status': 'ok', 'decision': 'same',
                          'context_hash': stable_hash(arm), 'audio_sha256': stable_hash('audio'),
                          'decoding_hash': run['decoding_hash'], 'latency_s': .1 if folder == self.right else .2}
                         for arm in ('baseline', 'grounded')]
            write_jsonl(folder / 'predictions.jsonl', self.rows)

    def test_paired_output_omits_text_and_flags_text_changes(self):
        result = compare(self.left, self.right)
        self.assertTrue(result['outputs_match'])
        self.assertNotIn('SYNTHETIC_DO_NOT_PRINT', json.dumps(result))
        self.assertAlmostEqual(result['arms']['grounded']['total_latency_reduction'], .5)
        self.rows[1]['text'] = 'changed'
        write_jsonl(self.right / 'predictions.jsonl', self.rows)
        result = compare(self.left, self.right)
        self.assertFalse(result['outputs_match'])
        self.assertEqual(result['different_outputs'], 1)

    def test_pair_comparison_rejects_changed_audio_or_incomplete_runs(self):
        for bad in [self.rows[:-1], [*self.rows, self.rows[0]],
                    [dict(self.rows[0], audio_sha256='d' * 64), self.rows[1]],
                    [dict(self.rows[0], latency_s=-1), self.rows[1]]]:
            write_jsonl(self.right / 'predictions.jsonl', bad)
            with self.assertRaises(ValueError):
                compare(self.left, self.right)

    def test_threads_and_reuse_cannot_change_together(self):
        metadata = self.right / 'run.json'
        report = json.loads(metadata.read_text('utf-8'))

        def change(**kwargs):
            report['config'].update(kwargs)
            report['decoding_hash'] = stable_hash(report['config'])
            write_json(metadata, report)
            write_jsonl(self.right / 'predictions.jsonl',
                        [dict(r, decoding_hash=report['decoding_hash']) for r in self.rows])

        change(cpu_threads=6)
        with self.assertRaisesRegex(ValueError, 'decoding options'):
            compare(self.left, self.right, vary_cpu_threads=True)
        change(reuse_encoder=False)
        with self.assertRaisesRegex(ValueError, 'vary-cpu-threads'):
            compare(self.left, self.right)
        result = compare(self.left, self.right, vary_cpu_threads=True)
        self.assertEqual((result['before_cpu_threads'], result['after_cpu_threads']), (4, 6))
        self.assertTrue(result['outputs_match'])
        change(cpu_threads=True)
        with self.assertRaises(ValueError):
            compare(self.left, self.right, vary_cpu_threads=True)

    def test_pair_comparison_demands_identical_parameters_except_reuse(self):
        metadata = self.right / 'run.json'
        report = json.loads(metadata.read_text('utf-8'))
        report['config']['beam_size'] = 1
        report['decoding_hash'] = stable_hash(report['config'])
        for row in self.rows:
            row['decoding_hash'] = report['decoding_hash']
        write_json(metadata, report)
        write_jsonl(self.right / 'predictions.jsonl', self.rows)
        with self.assertRaisesRegex(ValueError, 'decoding options'):
            compare(self.left, self.right)

    def test_frontend_comparison_keeps_reuse_fixed_and_checks_gate(self):
        def update(folder, **options):
            path = folder / "run.json"
            report = json.loads(path.read_text("utf-8"))
            report["config"].update(options)
            report["decoding_hash"] = stable_hash(report["config"])
            write_json(path, report)
            write_jsonl(folder / "predictions.jsonl",
                        [dict(r, decoding_hash=report["decoding_hash"]) for r in self.rows])
        update(self.left, speech_gate=True, gate="silero_whole_clip_v1")
        update(self.right, speech_gate=True, gate="silero_prefix_v1", audio_frontend="prefix")
        with self.assertRaisesRegex(ValueError, "vary-audio-frontend"):
            compare(self.left, self.right)
        with self.assertRaisesRegex(ValueError, "decoding options"):
            compare(self.left, self.right, vary_audio_frontend=True)
        update(self.right, reuse_encoder=False)
        self.assertTrue(compare(self.left, self.right, vary_audio_frontend=True)["outputs_match"])
        update(self.right, gate="silero_whole_clip_v1")
        with self.assertRaisesRegex(ValueError, "speech gate"):
            compare(self.left, self.right, vary_audio_frontend=True)


class FrozenJobsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.prepared, self.bound = root / "prepared", root / "bound"
        config = example_config()
        config["items"] = [config["items"][0], *config["items"][-2:]]
        write_json(root / "fixture.json", config)
        prepare(root / "fixture.json", self.prepared, arms=("baseline", "grounded"))
        case = config["items"][0]["id"]
        sample = root / f"{case}.wav"
        synthetic_wav(sample)
        write_jsonl(root / "source.jsonl", [{"id": case, "file": sample.name, "sha256": sha(sample)}])
        bind_audio(root, self.prepared, self.bound)

    def test_inference_does_not_open_answers_or_scoring_registry(self):
        for name in ("references.jsonl", "terms.json", "tts_config.json", "contexts.jsonl"):
            (self.prepared / name).unlink()
        self.assertEqual(len(load_jobs(self.prepared, self.bound)), 6)

    def test_request_contamination_duplicate_and_missing_rows_are_rejected(self):
        path = self.prepared / "inference.jsonl"
        jobs = read_jsonl(path)
        for rows in [[dict(jobs[0], answer="unexpected"), *jobs[1:]], jobs[1:], [*jobs, jobs[0]],
                     [dict(jobs[0], whisper_prompt="unbound"), *jobs[1:]]]:
            write_jsonl(path, rows)
            with self.assertRaises(ValueError):
                load_jobs(self.prepared, self.bound)

    def test_changed_audio_or_holdout_split_is_rejected(self):
        path = self.bound / "audio_manifest.jsonl"
        rows = read_jsonl(path)
        wav = self.bound / rows[0]["path"]
        raw = wav.read_bytes()
        wav.write_bytes(raw[:-2] + b"\0\0")
        with self.assertRaisesRegex(ValueError, "Audio bytes"):
            load_jobs(self.prepared, self.bound)
        rows[0]["split"] = "test"
        write_jsonl(path, rows)
        audit_path = self.bound / "audio_audit.json"
        audit = json.loads(audit_path.read_text(encoding="utf-8"))
        write_json(audit_path, {**audit, "audio_manifest_sha256": sha(path)})
        with self.assertRaisesRegex(ValueError, "synthetic audio"):
            load_jobs(self.prepared, self.bound)

    def test_failed_job_is_retained_and_exception_message_is_not_logged(self):
        job = load_jobs(self.prepared, self.bound)[0]
        engine = MagicMock()
        engine.decoder.model_id, engine.decoder.revision = "stub", "test"
        engine.transcribe.side_effect = RuntimeError("must-not-be-forwarded")
        result = run_job(job, engine, policy="guarded", settings_hash="0"*64)
        self.assertEqual((result["status"], result["text"]), ("failed", ""))
        self.assertEqual(result["audio_sha256"], job[1]["audio_sha256"])
        self.assertNotIn("must-not-be-forwarded", str(result))
