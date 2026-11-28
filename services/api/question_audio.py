from __future__ import annotations

import gzip
import io
import json
import wave
import zlib
from http.client import HTTPConnection, HTTPException
from threading import Lock
from urllib.parse import urlsplit

from .settings import validate_loopback_url


SAMPLE_RATES = {22_050, 24_000}
MAX_DURATION_S = 30
MAX_AUDIO_BYTES = max(SAMPLE_RATES) * MAX_DURATION_S * 2 + 4096


class QuestionAudioUnavailable(RuntimeError):
    pass


def _valid_wav(body: bytes) -> bool:
    try:
        with wave.open(io.BytesIO(body), "rb") as audio:
            frames = audio.getnframes()
            rate = audio.getframerate()
            return (rate in SAMPLE_RATES and audio.getnchannels() == 1 and audio.getsampwidth() == 2
                    and 0 < frames <= rate * MAX_DURATION_S and len(audio.readframes(frames)) == frames * 2)
    except (EOFError, wave.Error):
        return False


class LocalQuestionAudio:
    def __init__(self, url: str, token: str):
        address = urlsplit(validate_loopback_url(url, "RETEST_TTS_URL"))
        if not address.hostname or address.path or not token:
            raise ValueError("Question audio requires a loopback base URL and RETEST_TTS_TOKEN")
        self.address = address
        self.token = token
        self.slot = Lock()

    def synthesize(self, prompt: str) -> bytes:
        if not 1 <= len(prompt) <= 160 or not self.slot.acquire(blocking=False):
            raise QuestionAudioUnavailable("question_audio_unavailable")
        connection = HTTPConnection(self.address.hostname, self.address.port or 80, timeout=6)
        try:
            connection.request("POST", "/v1/question-audio", body=json.dumps({"text": prompt}).encode("utf-8"),
                               headers={"Content-Type": "application/json", "Accept-Encoding": "gzip",
                                        "X-Retest-TTS-Token": self.token})
            reply = connection.getresponse()
            if reply.status != 200 or reply.headers.get_content_type() != "audio/wav":
                raise QuestionAudioUnavailable("question_audio_unavailable")
            body = reply.read(MAX_AUDIO_BYTES + 1)
            encoding = reply.headers.get("Content-Encoding", "identity").lower()
            if encoding == "gzip" and len(body) <= MAX_AUDIO_BYTES:
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as packed:
                        body = packed.read(MAX_AUDIO_BYTES + 1)
                except (OSError, EOFError, zlib.error) as exc:
                    raise QuestionAudioUnavailable("question_audio_invalid") from exc
            elif encoding != "identity":
                raise QuestionAudioUnavailable("question_audio_invalid")
            if len(body) > MAX_AUDIO_BYTES or not _valid_wav(body):
                raise QuestionAudioUnavailable("question_audio_invalid")
            return body
        except TimeoutError as exc:
            raise QuestionAudioUnavailable("question_audio_timeout") from exc
        except (OSError, HTTPException) as exc:
            raise QuestionAudioUnavailable("question_audio_unavailable") from exc
        finally:
            connection.close()
            self.slot.release()
