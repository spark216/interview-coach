import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.teachers import compare_teachers, levenshtein, normalize_for_comparison


class TeacherTests(unittest.TestCase):
    def test_distance_and_normalization(self):
        self.assertEqual(levenshtein("lora", "lora"), 0)
        self.assertEqual(levenshtein("lora", "lura"), 1)
        self.assertEqual(normalize_for_comparison(" LoRA，ＲＡＧ! "), "lorarag")

    def test_comparison_builds_review_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            segments = [
                {"segment_id": "s1", "video_id": "v1"},
                {"segment_id": "s2", "video_id": "v1"},
            ]
            write_jsonl(root / "manifests" / "segments_draft_v1.jsonl", segments)
            common = {"model_id": "teacher", "model_revision": "r1"}
            write_jsonl(
                root / "imports" / "a.jsonl",
                [{**common, "segment_id": "s1", "text": "使用 LoRA"}, {**common, "segment_id": "s2", "text": "测试"}],
            )
            write_jsonl(
                root / "imports" / "b.jsonl",
                [{**common, "segment_id": "s1", "text": "使用 LoRA"}, {**common, "segment_id": "s2", "text": "不同"}],
            )
            summary = compare_teachers(root, "imports/a.jsonl", "imports/b.jsonl", accept_threshold=0.0)
            self.assertEqual(summary["segment_count"], 2)
            self.assertEqual(summary["silver_candidate_count"], 1)
            self.assertTrue((root / "derived" / "teacher_comparison_v1" / "review_queue_v1.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
