import http.client
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path

from interview_data_factory.common import write_jsonl
from interview_data_factory.review_server import create_server


class ReviewServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        clip = self.root / "clips" / "s1.wav"
        clip.parent.mkdir(parents=True)
        with wave.open(str(clip), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(16000)
            wav_file.writeframes(b"\x00\x00" * 160000)
        (self.root / "source.mp4").write_bytes(b"local-video")
        sample = {
            "segment_id": "s1",
            "video_id": "v1",
            "source_segment_hash": "abc",
            "sample_reason": "开头",
            "split": "train",
            "start_ms": 100000,
            "end_ms": 110000,
            "source_wav_duration_s": 120.0,
            "clip_duration_s": 10.0,
            "source_audio_start_time_s": 0.5,
            "clip_path": "clips/s1.wav",
            "source_path": "source.mp4",
            "waveform": [0.0] * 160,
        }
        write_jsonl(self.root / "manifests" / "review_sample_v1.jsonl", [sample])
        self.server = create_server(self.root, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.token = self.server.review_application.token

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def request(self, method, path, token=True, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        request_headers = dict(headers or {})
        if token:
            request_headers["X-Review-Token"] = self.token
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=request_headers)
        response = connection.getresponse()
        content = response.read()
        result = response.status, dict(response.getheaders()), content
        connection.close()
        return result

    def test_token_range_and_revision_conflict(self):
        status, _, _ = self.request("GET", "/api/state", token=False)
        self.assertEqual(status, 403)
        status, _, content = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(content)["samples"]), 1)
        status, headers, content = self.request("GET", f"/media/segment?id=s1&token={self.token}", headers={"Range": "bytes=0-99"})
        self.assertEqual(status, 206)
        self.assertEqual(len(content), 100)
        self.assertIn("bytes 0-99/", headers["Content-Range"])

        annotation = {
            "segment_id": "s1",
            "expected_revision": 0,
            "decision": "keep",
            "start_ms": 100000,
            "end_ms": 110000,
            "speaker_role": "candidate",
            "language_type": "code_switch",
            "transcript": "使用 LoRA",
            "overlap": False,
            "terms": ["LoRA"],
            "notes": "",
        }
        status, _, _ = self.request("POST", "/api/annotation", body=annotation)
        self.assertEqual(status, 200)
        status, _, content = self.request("POST", "/api/annotation", body=annotation)
        self.assertEqual(status, 409)
        self.assertEqual(json.loads(content)["current"]["revision"], 1)


if __name__ == "__main__":
    unittest.main()
