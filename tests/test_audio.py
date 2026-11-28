import tempfile
import unittest
import wave
from pathlib import Path

from interview_data_factory.audio import probe_wav


class AudioTests(unittest.TestCase):
    def test_probe_wav_uses_real_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            with wave.open(str(path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(16000)
                wav_file.writeframes(b"\x00\x00" * 16000)
            result = probe_wav(path)
            self.assertEqual(result["sample_rate"], 16000)
            self.assertEqual(result["channels"], 1)
            self.assertEqual(result["sample_width"], 2)
            self.assertEqual(result["frame_count"], 16000)
            self.assertEqual(result["duration_s"], 1.0)


if __name__ == "__main__":
    unittest.main()
