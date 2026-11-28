import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.media import recording_family_for_path
from interview_data_factory.split import automatic_counts, make_split


class SplitTests(unittest.TestCase):
    def test_expected_counts(self):
        self.assertEqual(automatic_counts(24), (16, 4, 4))
        self.assertEqual(automatic_counts(26), (18, 4, 4))

    def test_recording_family_normalization(self):
        self.assertEqual(recording_family_for_path("session (2).mp4"), "session")
        self.assertEqual(recording_family_for_path("session_apollotmp.mp4"), "session")
        self.assertEqual(recording_family_for_path("session.mp4"), "session")

    def test_split_is_deterministic_and_keeps_families_together(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = [
                {
                    "video_id": f"video_{index:016d}",
                    "source_sha256": f"{index:064x}",
                    "source_path": f"video_{index}.mp4",
                    "status": "ok",
                }
                for index in range(24)
            ]
            records[1]["source_path"] = "video_0 (2).mp4"
            records[2]["source_path"] = "video_0_apollotmp.mp4"
            write_jsonl(root / "manifests" / "video_inventory_v1.jsonl", records)
            first = make_split(root, seed="fixed")
            members = first["members"]
            self.assertEqual(len({member["video_id"] for member in members}), 24)
            self.assertEqual({member["split"] for member in members}, {"train", "dev", "test"})
            family_splits = {}
            for member in members:
                family_splits.setdefault(member["recording_family"], set()).add(member["split"])
            self.assertTrue(all(len(splits) == 1 for splits in family_splits.values()))
            self.assertEqual(sum(first["counts"].values()), 24)
            with self.assertRaises(FileExistsError):
                make_split(root, seed="fixed")


if __name__ == "__main__":
    unittest.main()
