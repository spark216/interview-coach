import unittest

from interview_data_factory.media import summarize_media
from interview_data_factory.vad import _cap_duration, _speech_intervals


class MediaAndVadTests(unittest.TestCase):
    def test_media_summary(self):
        raw = {
            "format": {"duration": "12.5", "format_name": "mov", "bit_rate": "1000"},
            "streams": [
                {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 480, "height": 270},
                {"index": 1, "codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2},
            ],
        }
        result = summarize_media(raw)
        self.assertEqual(result["duration_s"], 12.5)
        self.assertEqual(result["audio_streams"][0]["sample_rate"], 44100)
        self.assertEqual(result["video_streams"][0]["height"], 270)

    def test_speech_complement_and_duration_cap(self):
        speech = _speech_intervals(20.0, [(3.0, 5.0), (10.0, 11.0)], min_speech_s=0.5)
        self.assertEqual(speech, [(0.0, 3.0), (5.0, 10.0), (11.0, 20.0)])
        capped = _cap_duration([(0.0, 41.0)], max_segment_s=20.0)
        self.assertEqual(len(capped), 3)
        self.assertAlmostEqual(capped[-1][1], 41.0)
        self.assertTrue(all(end - start <= 20.0 for start, end in capped))


if __name__ == "__main__":
    unittest.main()
