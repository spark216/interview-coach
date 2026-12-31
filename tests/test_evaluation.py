import tempfile
import unittest
from itertools import product
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.evaluation import (
    cluster_ratio_interval, edit_counts, evaluate_predictions, mixed_tokens, sequence_levenshtein,
)


class EvaluationTests(unittest.TestCase):
    def test_alignment_preserves_distance_and_direction_including_empty_hypotheses(self):
        self.assertEqual(edit_counts(list("abc"), list("ad")), (1, 1, 0))
        self.assertEqual(edit_counts(["old"], ["new"]), (1, 0, 0))
        self.assertEqual(edit_counts([], ["inserted"]), (0, 0, 1))
        self.assertEqual(edit_counts(["gone"], []), (0, 1, 0))
        self.assertEqual(edit_counts(list("ab"), list("ba")), (2, 0, 0))
        examples = [list(x) for n in range(5) for x in product(("字", "term"), repeat=n)]
        for ref, hyp in product(examples, repeat=2):
            s, d, i = edit_counts(ref, hyp)
            self.assertEqual(s + d + i, sequence_levenshtein(ref, hyp))
            self.assertEqual(len(ref) - d + i, len(hyp))

    def test_cluster_intervals_resample_ratios_of_totals_and_exclude_undefined_draws(self):
        groups = [(1, 2), (10, 20), (0, 0)]
        ci, valid = cluster_ratio_interval(groups, 1000, 41)
        self.assertEqual(ci, [.5, .5])
        self.assertTrue(0 < valid < 1000)
        self.assertEqual(cluster_ratio_interval(groups, 1000, 41), (ci, valid))
        for data in ([(1, 3)], [(0, 0), (0, 0)]):
            self.assertEqual(cluster_ratio_interval(data, 1000, 41), (None, 0))
        for bad in ([(1, -1)], [(0, float("nan"))]):
            with self.assertRaises(ValueError):
                cluster_ratio_interval(bad, 10, 0)

    def test_mixed_tokenization_and_distance(self):
        self.assertEqual(mixed_tokens("使用 LoRA。"), ["使", "用", "lora"])
        self.assertEqual(sequence_levenshtein(["transformer", "很", "难"], ["transformer", "简", "单"]), 2)

    def test_prediction_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = [
                {
                    "segment_id": "s1",
                    "video_id": "v1",
                    "split": "dev",
                    "start_ms": 0,
                    "end_ms": 1000,
                    "reference_text": "使用 LoRA",
                    "language_guess": "mixed",
                },
                {
                    "segment_id": "s2",
                    "video_id": "v1",
                    "split": "dev",
                    "start_ms": 1000,
                    "end_ms": 2000,
                    "reference_text": "Transformer 很难",
                    "language_guess": "mixed",
                },
            ]
            write_jsonl(root / "manifest.jsonl", manifest)
            write_jsonl(
                root / "predictions.jsonl",
                [
                    {"segment_id": "s1", "text": "使用 LoRA", "model_id": "m", "model_revision": "r1", "latency_s": 0.2},
                    {"segment_id": "s2", "text": "Transformer 简单", "model_id": "m", "model_revision": "r1", "latency_s": 0.4},
                ],
            )
            result = evaluate_predictions(root, "manifest.jsonl", "predictions.jsonl", "result")
            self.assertAlmostEqual(result["metrics"]["mixed_token_error_rate"], 2 / 6)
            self.assertAlmostEqual(result["metrics"]["exact_match_rate"], 0.5)
            self.assertAlmostEqual(result["metrics"]["rtf"], 0.3)
            self.assertTrue((root / "result" / "error_alignment.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
