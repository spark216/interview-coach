from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from services.api.main import create_app
from services.api.settings import Settings


WEBM_BYTES = b"\x1a\x45\xdf\xa3" + b"\x00" * 60


class RetestAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(runtime_dir=Path(self.temp.name), api_token="test-token", max_audio_bytes=1024)
        self.client = TestClient(create_app(self.settings), base_url="http://127.0.0.1")
        self.client.headers.update({"X-Interview-Token": "test-token"})

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def practice(self, score=1):
        response = self.client.post("/api/practice/attempts", json={
            "topic_id": "transformer",
            "question_id": "transformer-main",
            "manual_transcript": "Q、K、V 是三个投影。",
            "self_score": score,
            "note": "还需要补充缩放因子。",
            "duration_ms": 1200,
        })
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_health_auth_and_topics(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["privacy"], "loopback_only")
        response = self.client.get("/api/topics", headers={"X-Interview-Token": "wrong"})
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/api/topics", headers={"Host": "example.com"})
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/api/topics")
        self.assertEqual(response.status_code, 200)
        topics = response.json()["topics"]
        self.assertEqual(len(topics), 6)
        self.assertEqual(topics[0]["progress"]["attempts"], 0)
        response = self.client.get("/api/topics/transformer")
        self.assertEqual(len(response.json()["questions"]), 2)

    def test_practice_audio_review_and_dashboard(self):
        attempt = self.practice()
        response = self.client.post(
            f"/api/attempts/{attempt['id']}/audio",
            files={"file": ("answer.webm", WEBM_BYTES, "audio/webm")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["audio"]["size"], len(WEBM_BYTES))
        response = self.client.get(
            f"/api/attempts/{attempt['id']}/audio", headers={"Range": "bytes=0-15"}
        )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, WEBM_BYTES[:16])
        self.assertIn("bytes 0-15/", response.headers["Content-Range"])
        response = self.client.get(
            f"/api/attempts/{attempt['id']}/audio", headers={"Range": "bytes=-"}
        )
        self.assertEqual(response.status_code, 416)
        response = self.client.get("/api/dashboard")
        self.assertEqual(response.json()["answers_count"], 1)
        self.assertEqual(response.json()["review_count"], 1)
        response = self.client.post(f"/api/attempts/{attempt['id']}/review", json={"resolved": True})
        self.assertTrue(response.json()["review_resolved"])
        self.assertEqual(self.client.get("/api/dashboard").json()["review_count"], 0)

    def test_attempt_history_is_local_paginated_and_explicit(self):
        path = "/api/attempts"
        denied = self.client.get(path, headers={"X-Interview-Token": "wrong"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get(path, headers={"Host": "example.com"}).status_code, 403)
        for query in ("scope=sessions", "limit=0", "limit=51", "offset=-1", "offset=2147483648"):
            self.assertEqual(self.client.get(f"{path}?{query}").status_code, 422, query)
        self.assertEqual(self.client.get(path).json(), {"items": [], "total": 0})

        created = [self.practice(1) for _ in range(14)]
        self.practice(2)
        session = self.client.post("/api/sessions", json={"mode": "quick"}).json()
        answer = self.client.post(f"/api/sessions/{session['id']}/answers", json={
            "expected_revision": 0, "manual_transcript": "An example.", "self_score": 0,
        }).json()["attempt"]
        upload = self.client.post(
            f"/api/attempts/{answer['id']}/audio", files={"file": ("sample.webm", WEBM_BYTES, "audio/webm")},
        )
        self.assertEqual(upload.status_code, 201)
        response = self.client.get(path + "?scope=answers&limit=1")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json()["total"], 16)
        item, = response.json()["items"]
        self.assertEqual(item["session_id"], session["id"])
        self.assertTrue(item["has_audio"])
        self.assertEqual(item["id"], answer["id"])
        self.assertEqual(item["question_prompt"], session["current_question"]["prompt"])
        self.assertEqual(set(item), {
            "id", "session_id", "topic_id", "question_id", "manual_transcript", "self_score", "duration_ms",
            "created_at", "has_audio", "review_resolved", "topic_title", "question_prompt", "expected_points",
            "custom_prompt",
        })
        self.assertFalse(item["custom_prompt"])
        single = self.client.get(path).json()
        self.assertEqual(single["total"], 15)
        self.assertEqual(len(single["items"]), 12)
        self.assertTrue(all(row["session_id"] is None for row in single["items"]))
        self.assertEqual(len(self.client.get("/api/dashboard").json()["reviews"]), 6)
        review = path + "?scope=review"
        page1 = self.client.get(review).json()
        page2 = self.client.get(review + "&offset=12").json()
        self.assertEqual(page1["total"], 15)
        self.assertEqual([row["id"] for row in page1["items"] + page2["items"]],
                         [answer["id"]] + [row["id"] for row in reversed(created)])
        self.assertEqual(self.client.get(review + "&offset=15").json()["items"], [])
        for resolved in (True, False):
            self.client.post(f"/api/attempts/{answer['id']}/review", json={"resolved": resolved})
            self.assertEqual(self.client.get(review).json()["total"], 15 - int(resolved))
            self.assertEqual(self.client.get(path + "?scope=answers").json()["items"][0]["review_resolved"], resolved)

    def test_active_session_outside_recent_preview(self):
        active = self.client.post("/api/sessions", json={"mode": "standard"}).json()
        for _ in range(4):
            session = self.client.post("/api/sessions", json={"mode": "quick"}).json()
            path = f"/api/sessions/{session['id']}"
            for index in range(3):
                saved = self.client.post(path + "/answers", json={"expected_revision": 2 * index, "self_score": 2})
                self.assertEqual(saved.json()["session"]["answered_count"], index + 1)
                self.client.post(path + "/advance", json={"expected_revision": 2 * index + 1})
        dashboard = self.client.get("/api/dashboard").json()
        self.assertEqual(dashboard["completed_sessions"], 4)
        self.assertEqual(len(dashboard["recent_sessions"]), 4)
        self.assertTrue(all(s["answered_count"] == 3 for s in dashboard["recent_sessions"]))
        self.assertEqual(dashboard["active_session"]["id"], active["id"])
        self.assertEqual(dashboard["active_session"]["answered_count"], 0)

    def test_audio_validation_and_model_unavailable(self):
        attempt = self.practice()
        response = self.client.post(
            f"/api/attempts/{attempt['id']}/audio",
            files={"file": ("answer.webm", b"not-a-webm-file!!", "audio/webm")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "invalid_audio_signature")
        response = self.client.post(
            f"/api/attempts/{attempt['id']}/audio",
            files={"file": ("answer.webm", WEBM_BYTES + b"\x00" * 1024, "audio/webm")},
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.json()["detail"], "audio_too_large")
        response = self.client.post(
            f"/api/attempts/{attempt['id']}/audio",
            files={"file": ("answer.webm", WEBM_BYTES, "audio/webm")},
        )
        self.assertEqual(response.status_code, 201)
        response = self.client.post("/api/models/asr/transcribe", json={"attempt_id": attempt["id"]})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "model_not_configured")
        response = self.client.post("/api/models/tts/synthesize", json={"text": "请介绍自己"})
        self.assertEqual(response.status_code, 503)

    def test_agent_fixture_is_explicit_and_does_not_enable_model_endpoints(self):
        self.assertEqual(self.client.get("/api/fixtures/question-audio").status_code, 404)
        session = self.client.post("/api/sessions", json={"mode": "standard"}).json()
        url = f"/api/sessions/{session['id']}/advance"
        response = self.client.post(url, json={"expected_revision": 0, "use_evidence_follow_up": True})
        self.assertEqual(response.status_code, 404)

        with TestClient(create_app(replace(self.settings, agent_fixture=True)), base_url="http://127.0.0.1") as fixture:
            self.assertEqual(fixture.get("/api/fixtures/question-audio").status_code, 403)
            fixture.headers.update(self.client.headers)
            audio = fixture.get("/api/fixtures/question-audio")
            self.assertEqual(audio.headers["Content-Type"], "audio/wav")
            self.assertEqual(audio.content[:4], b"RIFF")
            response = fixture.post(url, json={"expected_revision": 0, "use_evidence_follow_up": True})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()["detail"], "follow_up_not_available")
            self.assertEqual(fixture.post("/api/models/tts/synthesize", json={"text": "示例"}).status_code, 503)

    def test_project_follow_up_advances_once_and_survives_api_restart(self):
        settings = replace(self.settings, agent_fixture=True)
        with TestClient(create_app(settings), base_url="http://127.0.0.1", headers=self.client.headers) as fixture:
            session = fixture.post("/api/sessions", json={"mode": "standard"}).json()
            path = f"/api/sessions/{session['id']}"
            while session["current_question"]["id"] != "project-main":
                saved = fixture.post(path + "/answers", json={"expected_revision": session["revision"], "self_score": 1})
                session = fixture.post(path + "/advance", json={"expected_revision": saved.json()["session"]["revision"]}).json()

            request = {"expected_revision": session["revision"], "use_evidence_follow_up": True}
            not_saved = fixture.post(path + "/advance", json=request)
            self.assertEqual(not_saved.json()["detail"], "answer_required")
            evidence = "我负责实现索引并验证查询排序"
            saved = fixture.post(path + "/answers", json={
                "expected_revision": session["revision"], "self_score": 1, "manual_transcript": evidence + "。",
            }).json()
            request["expected_revision"] = saved["session"]["revision"]
            advanced = fixture.post(path + "/advance", json=request)
            self.assertEqual(advanced.status_code, 200, advanced.text)
            follow_up = advanced.json()["project_follow_up"]
            self.assertEqual(follow_up["quote"], evidence)
            self.assertEqual(follow_up["attempt_id"], saved["attempt"]["id"])
            self.assertEqual(fixture.post(path + "/advance", json=request).json()["detail"], "session_revision_conflict")

        with TestClient(create_app(settings), base_url="http://127.0.0.1", headers=self.client.headers) as restarted:
            session = restarted.get(path).json()
            self.assertEqual(session["current_question"]["prompt"], follow_up["prompt"])
            self.assertEqual(session["project_follow_up"], follow_up)
            saved = restarted.post(path + "/answers", json={"expected_revision": session["revision"], "self_score": 1})
            self.assertEqual(saved.status_code, 201)
            item = restarted.get("/api/attempts?scope=review").json()["items"][0]
            self.assertTrue(item["custom_prompt"])
            self.assertEqual(item["question_prompt"], follow_up["prompt"])
            self.assertEqual(item["expected_points"], [])
            self.assertTrue(restarted.get("/api/dashboard").json()["reviews"][0]["custom_prompt"])

    def test_audio_upload_retries_same_bytes_without_replacing_original(self):
        attempt = self.practice()
        url = f"/api/attempts/{attempt['id']}/audio"
        first = self.client.post(url, files={"file": ("answer.webm", WEBM_BYTES, "audio/webm")})
        retry = self.client.post(url, files={"file": ("answer.webm", WEBM_BYTES, "audio/webm")})
        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(retry.json()["audio"], first.json()["audio"])
        different = self.client.post(url, files={"file": ("answer.webm", WEBM_BYTES + b"changed", "audio/webm")})
        self.assertEqual(different.status_code, 409)
        self.assertEqual(self.client.get(url).content, WEBM_BYTES)
        self.assertEqual(len(list((self.settings.runtime_dir / "audio").iterdir())), 1)

    def test_session_flow_revision_and_report(self):
        response = self.client.post("/api/sessions", json={"mode": "quick"})
        self.assertEqual(response.status_code, 201)
        session = response.json()
        self.assertEqual(session["question_count"], 3)
        self.assertEqual(session["current_question"]["id"], "english-intro")
        self.assertIsNone(session["current_attempt_id"])
        self.assertFalse(session["current_attempt_has_audio"])
        response = self.client.post(
            f"/api/sessions/{session['id']}/advance", json={"expected_revision": 0}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "answer_required")

        questions = ["english-intro", "transformer-main", "project-main"]
        for index, question_id in enumerate(questions):
            response = self.client.post(f"/api/sessions/{session['id']}/answers", json={
                "manual_transcript": f"第 {index + 1} 题的手动回答",
                "self_score": index,
                "note": "用户自己的复盘",
                "duration_ms": 2000,
                "expected_revision": index * 2,
            })
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["attempt"]["question_id"], question_id)
            if index == 0:
                attempt_id = response.json()["attempt"]["id"]
                resumed = self.client.get(f"/api/sessions/{session['id']}").json()
                self.assertEqual(resumed["current_attempt_id"], attempt_id)
                self.assertFalse(resumed["current_attempt_has_audio"])
                uploaded = self.client.post(
                    f"/api/attempts/{attempt_id}/audio",
                    files={"file": ("answer.webm", WEBM_BYTES, "audio/webm")},
                )
                self.assertEqual(uploaded.status_code, 201)
                resumed = self.client.get(f"/api/sessions/{session['id']}").json()
                self.assertEqual(resumed["current_attempt_id"], attempt_id)
                self.assertTrue(resumed["current_attempt_has_audio"])
                duplicate = self.client.post(f"/api/sessions/{session['id']}/answers", json={
                    "manual_transcript": "网络重试",
                    "self_score": 1,
                    "expected_revision": 1,
                })
                self.assertEqual(duplicate.status_code, 409)
                self.assertEqual(duplicate.json()["detail"], "answer_already_submitted")
            response = self.client.post(
                f"/api/sessions/{session['id']}/advance", json={"expected_revision": index * 2 + 1}
            )
            self.assertEqual(response.status_code, 200, response.text)
        completed = response.json()
        self.assertEqual(completed["status"], "completed")
        self.assertIsNone(completed["current_question"])
        self.assertIsNone(completed["current_attempt_id"])
        response = self.client.get(f"/api/sessions/{session['id']}/report")
        report = response.json()
        self.assertEqual(report["evaluation_type"], "user_self_assessment")
        self.assertEqual(len(report["attempts"]), 3)
        self.assertEqual(report["score_counts"], {"0": 1, "1": 1, "2": 1})
        response = self.client.post(
            f"/api/sessions/{session['id']}/advance", json={"expected_revision": 6}
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "session_already_completed")


if __name__ == "__main__":
    unittest.main()
