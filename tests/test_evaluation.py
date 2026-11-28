import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.evaluation import evaluate_predictions, mixed_tokens, sequence_levenshtein


class EvaluationTests(unittest.TestCase):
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
