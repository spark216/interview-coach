from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from scripts.project_follow_up_service import SelectorServer, load_selector_config
from services.api.follow_up import LocalModelFollowUp, SELECTOR_ENGINE
from services.api.follow_up_v2 import POLICY, PersonalEvidenceFollowUp
from services.api.main import create_app
from services.api.settings import Settings


class SelectorConfigTests(unittest.TestCase):
    def test_missing_settings_are_not_replaced_by_embedded_defaults(self):
        with patch.object(Path, "read_text", side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                load_selector_config()

    def test_bad_local_configuration_is_not_echoed(self):
        for raw in ("{", "[]", '{"system":"","examples":[]}', '{"system":"aaa","examples":[["bbb","C"]]}'):
            with self.subTest(length=len(raw)), patch.object(Path, "read_text", return_value=raw):
                with self.assertRaises(ValueError) as err:
                    load_selector_config()
                self.assertNotIn(raw, str(err.exception))


class ProjectFollowUpTransportTests(unittest.TestCase):
    def setUp(self):
        self.selector = Mock(gpu=0)
        self.selector.choose.return_value = "verification"
        self.server = SelectorServer(0, self.selector, "test-token")
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        patched = patch("scripts.project_follow_up_service.require_headroom", return_value=24000)
        patched.start()
        self.addCleanup(patched.stop)
        self.adapter = LocalModelFollowUp(f"http://127.0.0.1:{self.port}", "test-token")
        self.quote = "我负责实现了笔记检索，用固定查询验证排序"
        self.attempt = {"id": "local-only", "manual_transcript": self.quote + "。此句不发给模型。", "audio": "private"}

    def test_remote_decision_uses_only_the_supported_candidate(self):
        result = self.adapter(self.attempt)
        self.selector.choose.assert_called_once_with(self.quote)
        self.assertEqual((result["mode"], result["source"], result["engine"]), ("anchored", "model", SELECTOR_ENGINE))
        self.assertEqual(result["quote"], self.quote)
        self.assertEqual(result["attempt_id"], "local-only")

        self.selector.choose.return_value = "clarify"
        result = self.adapter(self.attempt)
        self.assertEqual((result["mode"], result["reason"]), ("clarify", "insufficient_evidence"))
        self.assertNotIn("quote", result)

    def test_guard_and_invalid_or_unavailable_provider_fall_back(self):
        guarded = self.adapter({**self.attempt, "manual_transcript": "做过项目。"})
        self.assertEqual((guarded["mode"], guarded["source"]), ("clarify", "guard"))
        self.selector.choose.assert_not_called()

        self.selector.choose.return_value = "unvalidated"
        invalid = self.adapter(self.attempt)
        self.assertEqual((invalid["mode"], invalid["reason"]), ("fixed", "invalid_evidence"))
        self.assertNotIn("prompt", invalid)

        unauthorized = LocalModelFollowUp(f"http://127.0.0.1:{self.port}", "wrong-token")(self.attempt)
        self.assertEqual((unauthorized["mode"], unauthorized["reason"]), ("fixed", "unavailable"))

    def test_origin_and_payload_guards_run_before_model(self):
        for extra_headers, payload, status in [
            ({"Origin": "http://127.0.0.1:5173"}, {"text": self.quote}, 403),
            ({"Host": "example.test"}, {"text": self.quote}, 403),
            ({}, {"text": self.quote, "attempt_id": "prohibited"}, 400),
            ({}, {"text": "x" * 121}, 400),
        ]:
            connection = HTTPConnection("127.0.0.1", self.port, timeout=2)
            try:
                connection.request("POST", "/v1/project-follow-up", body=json.dumps(payload), headers={
                    "X-Retest-LLM-Token": "test-token", "Content-Type": "application/json", **extra_headers,
                })
                reply = connection.getresponse()
                self.assertEqual(reply.status, status)
                reply.read()
            finally:
                connection.close()
        self.selector.choose.assert_not_called()

    def test_timeout_returns_fixed_without_retry(self):
        with patch("services.api.follow_up.HTTPConnection") as factory:
            factory.return_value.getresponse.side_effect = TimeoutError
            result = self.adapter(self.attempt)
            self.assertEqual((result["mode"], result["reason"]), ("fixed", "timeout"))
            factory.return_value.request.assert_called_once()
            factory.return_value.close.assert_called_once()


class PersonalEvidenceTests(unittest.TestCase):
    @staticmethod
    def anchored(attempt):
        return {"attempt_id": attempt["id"], "mode": "anchored", "reason": "verification",
                "quote": attempt["manual_transcript"], "source": "model", "prompt": "怎样验证？"}

    def test_team_and_plans_clarify_without_contacting_model(self):
        upstream = Mock()
        policy = PersonalEvidenceFollowUp(upstream)
        for text in ("我们实现了电子日程的自动提醒。", "我打算实现日期回显。", "我实现了一个功能。"):
            with self.subTest(text=text):
                result = policy({"id": "a", "manual_transcript": text})
                self.assertEqual((result["mode"], result["source"], result["policy"]), ("clarify", "guard", POLICY))
        upstream.assert_not_called()

    def test_later_personal_action_changes_focus_only_for_completed_validation(self):
        upstream = Mock(side_effect=self.anchored)
        policy = PersonalEvidenceFollowUp(upstream)
        quote = "后来我编写了邮件过滤条件，用保留邮件核对分类结果"
        result = policy({"id": "a", "manual_transcript": "团队做了邮件整理工具。" + quote + "。"})
        self.assertEqual((result["quote"], result["focus"]), (quote, "coverage_gap"))
        upstream.assert_called_once_with({"id": "a", "manual_transcript": quote})
        planned = policy({"id": "b", "manual_transcript": "我加了邮件过滤条件，计划用保留邮件核对分类结果。"})
        self.assertEqual(planned["focus"], "verification")

    def test_invalid_quote_and_timeout_preserve_fixed_fallback(self):
        quote = {"id": "a", "manual_transcript": "我实现了实验记录的重复项检查。"}
        invalid = PersonalEvidenceFollowUp(lambda _: {"mode": "anchored", "quote": "无效内容"})(quote)
        self.assertEqual((invalid["mode"], invalid["reason"]), ("fixed", "invalid_evidence"))
        failed = PersonalEvidenceFollowUp(lambda _: {"mode": "fixed", "reason": "timeout"})(quote)
        self.assertEqual((failed["mode"], failed["reason"]), ("fixed", "timeout"))

    def test_opt_in_policy_is_used_by_session_advance_and_persisted(self):
        with tempfile.TemporaryDirectory() as runtime, patch("services.api.main.LocalModelFollowUp") as model:
            model.return_value.side_effect = self.anchored
            settings = Settings(Path(runtime), "test-token", agent_model_experiment=True,
                                llm_url="http://127.0.0.1:1", llm_token="test-llm", follow_up_policy=POLICY)
            with TestClient(create_app(settings), base_url="http://127.0.0.1", headers={"X-Interview-Token": "test-token"}) as client:
                session = client.post("/api/sessions", json={"mode": "standard"}).json()
                route = f"/api/sessions/{session['id']}"
                while session["current_question"]["id"] != "project-main":
                    saved = client.post(route + "/answers", json={"expected_revision": session["revision"], "self_score": 1}).json()
                    session = client.post(route + "/advance", json={"expected_revision": saved["session"]["revision"]}).json()
                quote = "后来我修复了金额录入的四舍五入问题，用固定小数核对改动后的账单"
                saved = client.post(route + "/answers", json={"expected_revision": session["revision"], "self_score": 1,
                                                                "manual_transcript": "我们做了台账工具。" + quote + "。"}).json()
                response = client.post(route + "/advance", json={"expected_revision": saved["session"]["revision"],
                                                                  "use_evidence_follow_up": True})
                self.assertEqual(response.status_code, 200)
                result = response.json()["project_follow_up"]
                self.assertEqual((result["policy"], result["focus"], result["quote"]), (POLICY, "coverage_gap", quote))
                self.assertEqual(client.get(route).json()["project_follow_up"], result)
                model.return_value.assert_called_once_with({"id": saved["attempt"]["id"], "manual_transcript": quote})


if __name__ == "__main__":
    unittest.main()
