import unittest

from interview_data_factory.review_sample import select_video_segments


class ReviewSampleTests(unittest.TestCase):
    def setUp(self):
        self.segments = [
            {"segment_id": f"v1_{index:06d}", "video_id": "v1", "start_ms": index * 10000, "end_ms": index * 10000 + 9000}
            for index in range(10)
        ]

    def test_stratified_selection(self):
        selected = select_video_segments(self.segments, per_video=3, seed="fixed")
        self.assertEqual([reason for _, reason in selected], ["开头", "中间", "结尾"])
        self.assertEqual([segment["segment_id"] for segment, _ in selected], ["v1_000000", "v1_000005", "v1_000009"])

    def test_selection_has_no_duplicates(self):
        selected = select_video_segments(self.segments, per_video=8, seed="fixed")
        self.assertEqual(len(selected), 8)
        self.assertEqual(len({segment["segment_id"] for segment, _ in selected}), 8)
        short = select_video_segments(self.segments[:1], per_video=5, seed="fixed")
        self.assertEqual(len(short), 1)


if __name__ == "__main__":
    unittest.main()
