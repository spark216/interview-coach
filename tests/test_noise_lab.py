"""The public app can exercise the experiment boundary without loading ML packages."""
from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scripts.noise_lab_data import plans, prepare, read_source, VOICES
from services.api.main import create_app
from services.api.noise_lab import LabBusy, NoiseLab
from services.api.settings import Settings


class NoiseLabTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def client(self, *, demo=True, configured=True):
        settings = Settings(self.root, "fixture", content_profile="demo" if demo else "",
                            noise_lab_dir=self.root / "local" if configured else None)
        return TestClient(create_app(settings), base_url="http://127.0.0.1:8767")

    def test_splits_have_unique_prompts_and_separate_evaluation_voices(self):
        data = plans()
        self.assertEqual({k: len(rows) for k, rows in data.items()},
                         {"train": 64, "dev": 16, "eval": 24, "verify": 24})
        for key in ("text", "id"):
            self.assertEqual(len({item[key] for rows in data.values() for item in rows}), 128)
        for lang in ("zh", "en"):
            self.assertNotEqual(VOICES["train"][lang], VOICES["eval"][lang])
        self.assertNotIn(VOICES["verify"]["zh"], {VOICES[k]["zh"] for k in ("train", "dev", "eval")})
        self.assertTrue(all(item["language"] == "zh" for item in data["verify"]))
        words = [item["parts"][1][1] for rows in data.values() for item in rows if "parts" in item]
        self.assertEqual(len(set(words)), 52)
        target = self.root / "new"
        prepare(target)
        with self.assertRaises(FileExistsError):
            prepare(target)

    def test_wav_binding_rejects_wrong_voice_digest_reuse_or_other_split(self):
        folder = self.root / "train"
        folder.mkdir()
        plan = plans()["train"][0]
        file = folder / (plan["id"] + ".wav")
        with wave.open(str(file), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            f.writeframes(bytes([2, 3]) * 32000)
        record = {"id": plan["id"], "file": file.name, "split": "synthetic_dev",
                  "language": plan["language"], "reference": plan["text"], "voices": VOICES["train"],
                  "engine": "Windows preinstalled SAPI", "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}

        def read(values, seen):
            (folder / "source.jsonl").write_text(json.dumps({**record, **values}), encoding="utf-8")
            return read_source(self.root, "train", seen)

        with patch("scripts.noise_lab_data.plans", return_value={"train": [plan]}):
            seen = set()
            self.assertEqual(len(read({}, seen)[0]), 64000)
            with self.assertRaisesRegex(ValueError, "duplicated"):
                read({}, seen)
            for key, value in (("voices", VOICES["eval"]), ("reference", "unrelated"), ("file", "../x.wav"),
                               ("split", "other"), ("sha256", "0" * 64), ("engine", "microphone")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    read({key: value}, set())

    def test_unconfigured_lab_does_not_touch_models(self):
        with self.client(configured=False) as client, patch("services.api.noise_lab._evaluate") as run:
            client.headers["x-interview-token"] = "fixture"
            self.assertEqual(client.get("/api/benchmarks/noise").json(), {"configured": False})
            self.assertEqual(client.post("/api/benchmarks/noise/run").status_code, 503)
            run.assert_not_called()

    def test_local_experiment_is_not_available_in_personal_mode(self):
        # Use a test library to keep the personal seed out of the public build.
        from services.api.content import get_library
        with patch("services.api.main.get_library", return_value=get_library("demo")):
            with self.client(demo=False) as client, patch("services.api.noise_lab._evaluate") as run:
                client.headers["x-interview-token"] = "fixture"
                self.assertFalse(client.get("/api/benchmarks/noise").json()["configured"])
                self.assertEqual(client.post("/api/benchmarks/noise/run").status_code, 503)
                run.assert_not_called()

    def test_model_endpoint_accepts_only_authenticated_empty_request(self):
        path = "/api/benchmarks/noise/run"
        with self.client() as client, patch("services.api.noise_lab._evaluate", return_value={"groups": {}}) as run:
            self.assertEqual(client.post(path).status_code, 403)
            client.headers["x-interview-token"] = "fixture"
            self.assertEqual(client.post(path + "?file=sample").status_code, 400)
            self.assertEqual(client.post(path, json={"path": "unwanted"}).status_code, 400)
            self.assertEqual(client.post(path, content=b"audio").status_code, 400)
            self.assertEqual(client.post(path, headers={"Origin": "https://example.com"}).status_code, 403)
            run.assert_not_called()
            self.assertTrue(client.get("/api/benchmarks/noise").json()["configured"])
            self.assertEqual(client.post(path).json(), {"groups": {}})
            run.assert_called_once_with(self.root / "local")

    def test_lab_preserves_privacy_and_releases_slot_after_failure(self):
        with self.client() as client, patch("services.api.noise_lab._evaluate",
                                          side_effect=[ValueError("hidden-path"), {"groups": {}}]):
            client.headers["x-interview-token"] = "fixture"
            response = client.post("/api/benchmarks/noise/run")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("hidden-path", response.text)
            self.assertEqual(client.post("/api/benchmarks/noise/run").status_code, 200)

    def test_only_one_replay_can_run(self):
        lab = NoiseLab(self.root)
        entered, resume = threading.Event(), threading.Event()

        def evaluate(_):
            entered.set()
            resume.wait(5)
            return {"groups": {}}

        with ThreadPoolExecutor(1) as pool, patch("services.api.noise_lab._evaluate", evaluate):
            first = pool.submit(lab.run)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(LabBusy):
                    lab.run()
            finally:
                resume.set()
            self.assertEqual(first.result(timeout=2), {"groups": {}})


if __name__ == "__main__":
    unittest.main()
