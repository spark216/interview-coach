import tempfile
import unittest
import wave
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.training_data import create_training_data


class TrainingDataTests(unittest.TestCase):
    def test_clip_and_jsonl_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root / "full.wav"
            with wave.open(str(audio), "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16000)
                writer.writeframes(b"\x00\x00" * 16000)
            records = [
                {"segment_id": "train1", "video_id": "v1", "split": "train", "audio_path": "full.wav", "start_ms": 100, "end_ms": 300, "text": "使用 LoRA", "training_candidate": True},
                {"segment_id": "dev1", "video_id": "v2", "split": "dev", "audio_path": "full.wav", "start_ms": 400, "end_ms": 600, "text": "测试", "training_candidate": True},
            ]
            write_jsonl(root / "manifests" / "train_dev_srt_segments_v1.jsonl", records)
            summary = create_training_data(root)
            self.assertEqual(summary["record_count"], 2)
            self.assertEqual(summary["split_counts"], {"train": 1, "dev": 1})
            self.assertFalse(summary["contains_test"])
            train = (root / "list" / "train.jsonl").read_text(encoding="utf-8")
            self.assertIn("使用 LoRA", train)
            self.assertIn("source_len", train)


if __name__ == "__main__":
    unittest.main()
