from __future__ import annotations

import gzip
import io
import json
import tempfile
import unittest
import wave
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.api.main import create_app
from services.api.question_audio import MAX_AUDIO_BYTES, LocalQuestionAudio, QuestionAudioUnavailable
from services.api.settings import Settings


def wav(rate=22_050):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        writer.writeframes(b"\x20\x10" * 2048)
    return buffer.getvalue()


class QuestionAudioTests(unittest.TestCase):
    def test_gzip_response_preserves_pcm_and_rejects_unbounded_expansion(self):
        adapter = LocalQuestionAudio("http://127.0.0.1:26850", "test-token")
        headers = Message()
        headers["Content-Type"] = "audio/wav"
        headers["Content-Encoding"] = "gzip"
        with patch("services.api.question_audio.HTTPConnection") as connection:
            reply = connection.return_value.getresponse.return_value
            reply.status, reply.headers = 200, headers
            reply.read.return_value = gzip.compress(wav())
            self.assertEqual(adapter.synthesize("请介绍项目的验证方法。"), wav())
            self.assertEqual(connection.return_value.request.call_args.kwargs["headers"]["Accept-Encoding"], "gzip")
            for malformed in (b"no gzip", gzip.compress(b"x" * (MAX_AUDIO_BYTES + 1))):
                reply.read.return_value = malformed
                with self.assertRaisesRegex(QuestionAudioUnavailable, "question_audio_invalid"):
                    adapter.synthesize("请介绍项目的验证方法。")

    def test_adapter_sends_prompt_only_and_validates_pcm(self):
        adapter = LocalQuestionAudio("http://127.0.0.1:26850", "test-token")
        prompt = "怎样设计对照，确认改动带来的收益？"
        headers = Message()
        headers["Content-Type"] = "audio/wav"
        with patch("services.api.question_audio.HTTPConnection") as connection:
            reply = connection.return_value.getresponse.return_value
            reply.status, reply.headers = 200, headers
            reply.read.return_value = wav()
            self.assertEqual(adapter.synthesize(prompt), wav())
            sent = connection.return_value.request.call_args
            self.assertEqual(sent.args, ("POST", "/v1/question-audio"))
            self.assertEqual(json.loads(sent.kwargs["body"]), {"text": prompt})
            for malformed in (b"not audio", wav()[:-5], wav(rate=8000)):
                reply.read.return_value = malformed
                with self.assertRaisesRegex(QuestionAudioUnavailable, "question_audio_invalid"):
                    adapter.synthesize(prompt)
            connection.return_value.getresponse.side_effect = TimeoutError
            with self.assertRaisesRegex(QuestionAudioUnavailable, "question_audio_timeout"):
                adapter.synthesize(prompt)
            self.assertEqual(connection.return_value.request.call_count, 5)

    def test_only_current_project_prompt_can_be_read_and_errors_keep_text(self):
        with tempfile.TemporaryDirectory() as temporary, patch("services.api.main.LocalQuestionAudio") as speaker:
            render = speaker.return_value.synthesize
            render.return_value = wav()
            settings = Settings(runtime_dir=Path(temporary), api_token="test-token", agent_model_experiment=True,
                                llm_url="http://127.0.0.1:26849", llm_token="llm-token",
                                tts_url="http://127.0.0.1:26850", tts_token="tts-token")
            with TestClient(create_app(settings), base_url="http://127.0.0.1", headers={"X-Interview-Token": "test-token"}) as client:
                session = client.post("/api/sessions", json={"mode": "standard"}).json()
                path = f"/api/sessions/{session['id']}"
                read = path + "/question-audio?question_id=project-baseline"
                self.assertEqual(client.get(read).status_code, 409)
                render.assert_not_called()
                for _ in range(7):
                    saved = client.post(path + "/answers", json={"expected_revision": session["revision"],
                                                                   "manual_transcript": "不要发送这句回答", "self_score": 1}).json()
                    session = client.post(path + "/advance", json={"expected_revision": saved["session"]["revision"]}).json()
                response = client.get(read)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.content, wav())
                render.assert_called_once_with(session["current_question"]["prompt"])
                self.assertEqual(client.get(path + "/question-audio?question_id=project-main").status_code, 409)
                render.side_effect = QuestionAudioUnavailable("question_audio_unavailable")
                self.assertEqual(client.get(read).status_code, 503)
                self.assertEqual(client.get(path).json()["current_question"], session["current_question"])
