import json
import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import atomic_write_json, write_jsonl
from interview_data_factory.final_test import freeze, init_tasks, validate_final_inputs
from interview_data_factory.asr_workers import DEFAULT_MODEL, SENSEVOICE_MODEL
from interview_data_factory.router_evaluation import percentile, replay_gold, score


class RouterEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.terms = self.root / "terms.json"
        atomic_write_json(self.terms, {"version": "fixture", "terms": [{"canonical": "LoRA", "aliases": ["LoRA"]}]})
        self.manifest = [
            {"segment_id": "s1", "video_id": "v1", "split": "dev", "start_ms": 0, "end_ms": 1000,
             "reference_text": "hello world", "language_guess": "en", "language_type": "english_intro", "noise_label": "clean", "term_exposure": "none"},
            {"segment_id": "s2", "video_id": "v2", "split": "dev", "start_ms": 0, "end_ms": 1000,
             "reference_text": "使用 LoRA", "language_guess": "mixed"}]

    def tearDown(self):
        self.temp.cleanup()

    def test_same_normalization_and_known_metrics(self):
        predictions = [{"segment_id": "s1", "text": "ＨＥＬＬＯ, world!", "latency_s": 0.1, "language_guess": "zh"},
                       {"segment_id": "s2", "text": "使用 LoRA", "latency_s": 0.3}]
        result = score(self.manifest, predictions, self.terms)
        metrics = result["metrics"]
        self.assertEqual(metrics["reference_tokens"], 5)
        self.assertEqual(metrics["mixed_token_error_rate"], 0)
        self.assertEqual(metrics["character_error_rate"], 0)
        self.assertEqual(metrics["english_wer"], 0)
        self.assertAlmostEqual(metrics["rtf"], 0.2)
        self.assertAlmostEqual(metrics["latency_p50_s"], 0.2)
        self.assertAlmostEqual(metrics["latency_p95_s"], 0.29)
        self.assertEqual(metrics["term_occurrence"]["recall"], 1)
        self.assertEqual(metrics["language_error_rate"], 1)
        self.assertIn("unannotated", result["slices"]["noise_label"])

    def test_false_hotword_and_missing_failure(self):
        result = score(self.manifest, [{"segment_id": "s1", "text": "hello LoRA"}], self.terms)
        metrics = result["metrics"]
        self.assertEqual(metrics["hotword_false_occurrences"], 1)
        self.assertEqual(metrics["hotword_false_segment_rate"], 0.5)
        self.assertEqual(metrics["failure_rate"], 0.5)
        self.assertEqual(metrics["empty_text_rate"], 0.5)
        self.assertIsNone(metrics["latency_p50_s"])

    def test_revision_drift_and_duplicate_missing_cached_reference(self):
        rows = [{"segment_id": "s1", "text": "hello", "model_id": "m", "model_revision": "a"},
                {"segment_id": "s2", "text": "hello", "model_id": "m", "model_revision": "b"}]
        with self.assertRaisesRegex(ValueError, "revision drift"):
            score(self.manifest, rows, self.terms)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            score(self.manifest, [rows[0], rows[0]], self.terms)
        with self.assertRaisesRegex(ValueError, "reference differs"):
            score(self.manifest, [{"segment_id": "s1", "hypothesis_text": "x", "reference_text": "edited gold"}], self.terms)
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            score(self.manifest, [{"segment_id": "test-leak", "text": "x"}], self.terms)

    def test_cascade_multiple_models_allowed_and_empty_reference(self):
        rows = [{"segment_id": "s1", "text": "hello", "model_id": "sense", "model_revision": "a"},
                {"segment_id": "s2", "text": "hello", "model_id": "para", "model_revision": "b"}]
        self.assertEqual(len(score(self.manifest, rows, self.terms)["model_versions"]), 2)
        self.manifest[0]["reference_text"] = ""
        result = score(self.manifest, [], self.terms)
        self.assertIsNone(result["metrics"]["english_wer"])

    def test_replay_reports_missing_instead_of_fabricating(self):
        project = self.root
        records = [{**self.manifest[0], "segment_id": str(i), "text_validated": True, "clip_path": "absent.wav"} for i in range(23)]
        write_jsonl(project / "data/manifests/gold_dev_v1.jsonl", records)
        result = replay_gold(project, project / "attempt.json")
        self.assertEqual(result["status"], "blocked_missing_predictions")
        self.assertNotIn("runs", result)

    def test_percentile_no_samples(self):
        self.assertIsNone(percentile([], 0.95))
        self.assertEqual(percentile([2], 0.95), 2)


class FinalTestTests(unittest.TestCase):
    def test_freeze_tracks_code_models_and_lexicon_without_gpu(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            atomic_write_json(root / "data/manifests/split_draft_v1.json", {"members": []})
            atomic_write_json(root / "terms/core_cs_ai_v1.json", {"version": "fixture", "terms": []})
            atomic_write_json(root / "inventory.json", {"source_splits": ["train"], "source_manifest_sha256": "fixture"})
            config = {"models": {}}
            for route, model in [("sensevoice", SENSEVOICE_MODEL), ("paraformer_hotword10", DEFAULT_MODEL)]:
                folder = root / "models" / route
                folder.mkdir(parents=True)
                (folder / "model.pt").write_bytes(b"fixture")
                config["models"][route] = {"model_id": model, "local_path": "models/" + route, "device": "cpu"}
            atomic_write_json(root / "config.json", config)
            result = freeze(root, root / "config.json", root / "inventory.json", root / "freeze.json")
            self.assertEqual(result["test_status"], "尚未完成")
            self.assertEqual(len(result["models"]), 2)
            with self.assertRaises(FileExistsError):
                freeze(root, root / "config.json", root / "inventory.json", root / "freeze.json")
            (root / "src").mkdir()
            (root / "src/changed.py").write_text("# code changed")
            with self.assertRaisesRegex(ValueError, "Code changed"):
                validate_final_inputs(root, result, [])

    def test_registry_contains_only_four_test_videos_and_no_annotations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            members = [{"video_id": "test-" + str(i), "recording_family": str(i), "split": "test"} for i in range(4)]
            members.append({"video_id": "dev", "recording_family": "dev", "split": "dev"})
            atomic_write_json(root / "data/manifests/split_draft_v1.json", {"members": members})
            output = root / "tasks.json"
            result = init_tasks(root, output)
            self.assertEqual(len(result["tasks"]), 4)
            self.assertEqual(result["status"], "尚未完成")
            self.assertTrue(all(t["reviewer_a"] is None for t in result["tasks"]))
            with self.assertRaises(FileExistsError):
                init_tasks(root, output)

    def test_unfrozen_or_changed_code_is_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError):
                validate_final_inputs(root, {"status": "draft"}, [])
            with self.assertRaises(ValueError):
                validate_final_inputs(root, {"status": "frozen_before_test_inference", "source_files": {"fake": "hash"}}, [])


if __name__ == "__main__":
    unittest.main()
