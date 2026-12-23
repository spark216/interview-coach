"""Local model contracts exercised without a GPU, optional ML imports or user data."""
from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from interview_data_factory.local_whisper import (
    DecodeSettings, FasterWhisperDecoder, make_engine, snapshot_revision,
)
from scripts.asr_context_audio import bind_audio, sha
from scripts.asr_context_eval import prepare, read_jsonl, write_json, write_jsonl
from scripts.asr_whisper_eval import load_jobs, run_job
from scripts.synthetic_context_config import example_config


def synthetic_wav(path):
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x01" * 3200)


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
