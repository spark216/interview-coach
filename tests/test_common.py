import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import ensure_local_path, read_jsonl, sha256_file, write_jsonl


class CommonTests(unittest.TestCase):
    def test_local_paths_and_remote_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = ensure_local_path(root, "nested/audio.wav")
            self.assertEqual(local, (root / "nested" / "audio.wav").resolve())
            with self.assertRaises(ValueError):
                ensure_local_path(root, "https://example.com/private.mp4")
            with self.assertRaises(ValueError):
                ensure_local_path(root, "../outside.mp4")

    def test_hash_and_jsonl_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = root / "payload.bin"
            payload.write_bytes(b"abc")
            self.assertEqual(sha256_file(payload), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
            records = [{"text": "中英混合 LoRA", "value": 1}]
            output = root / "nested" / "records.jsonl"
            write_jsonl(output, records)
            self.assertEqual(read_jsonl(output), records)


if __name__ == "__main__":
    unittest.main()
