import json
import tempfile
import unittest
from pathlib import Path

from interview_data_factory.terms import evaluate_term_recall


class TermTests(unittest.TestCase):
    def test_occurrence_recall_and_ascii_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "terms.json"
            path.write_text(json.dumps({"version": "test", "terms": [{"canonical": "LoRA", "aliases": ["LoRA"]}, {"canonical": "AI", "aliases": ["AI"]}]}), encoding="utf-8")
            rows = [
                {"reference_text": "使用 LoRA", "hypothesis_text": "使用 LoRA"},
                {"reference_text": "AI 和 said", "hypothesis_text": "said"},
            ]
            result = evaluate_term_recall(rows, path)
            self.assertEqual(result["reference_occurrences"], 2)
            self.assertEqual(result["matched_occurrences"], 1)
            self.assertEqual(result["recall"], 0.5)


if __name__ == "__main__":
    unittest.main()
