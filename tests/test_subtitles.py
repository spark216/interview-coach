import tempfile
import unittest
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.subtitles import calibrate_timeline, guess_language, match_subtitle_files, parse_srt


class SubtitleTests(unittest.TestCase):
    def test_parse_srt_and_language(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.srt"
            path.write_text(
                "1\n00:00:00,720 --> 00:00:02,000\n使用 <b>LoRA</b>\n第二行\n\n"
                "2\n00:00:02,500 --> 00:00:04,000\nEnglish text\n",
                encoding="utf-8-sig",
            )
            cues = parse_srt(path)
            self.assertEqual(len(cues), 2)
            self.assertEqual(cues[0]["start_ms"], 720)
            self.assertEqual(cues[0]["text"], "使用 LoRA 第二行")
        self.assertEqual(guess_language("中文文本"), "zh")
        self.assertEqual(guess_language("English text"), "en")
        self.assertEqual(guess_language("使用 LoRA"), "mixed")

    def test_timeline_calibration_recovers_offset(self):
        vad = [
            {"start_ms": 1000, "end_ms": 3000},
            {"start_ms": 5000, "end_ms": 7000},
        ]
        cues = [
            {"start_ms": 1600, "end_ms": 3600},
            {"start_ms": 5600, "end_ms": 7600},
        ]
        result = calibrate_timeline(cues, vad, duration_ms=10000, expected_offset_ms=600)
        self.assertEqual(result["offset_ms"], 600)
        self.assertEqual(result["speech_coverage"], 1.0)

    def test_family_inference_for_missing_variant_subtitle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = [
                {
                    "video_id": "v1",
                    "source_path": "session.mp4",
                    "duplicate_paths": [],
                    "recording_family": "session",
                    "duration_s": 100.0,
                },
                {
                    "video_id": "v2",
                    "source_path": "session (2).mp4",
                    "duplicate_paths": [],
                    "recording_family": "session",
                    "duration_s": 100.0,
                },
            ]
            write_jsonl(root / "manifests" / "video_inventory_v1.jsonl", records)
            subtitle = root / "文稿" / "session_文稿.srt"
            subtitle.parent.mkdir(parents=True)
            subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\n测试\n", encoding="utf-8")
            matches, missing = match_subtitle_files(root)
            inferred = [match for match in matches if match.get("mapping_method") == "recording_family_inferred"]
            self.assertEqual(len(inferred), 1)
            self.assertEqual(inferred[0]["video_id"], "v2")
            self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
