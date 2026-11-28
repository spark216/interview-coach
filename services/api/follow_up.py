from __future__ import annotations

import io
import json
import math
import re
import struct
import wave
from functools import lru_cache
from http.client import HTTPConnection, HTTPException
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from .settings import validate_loopback_url


PROJECT_INTRO = "project-main"
PROJECT_FOLLOW_UP = "project-baseline"
SELECTOR_ENGINE = "qwen-project-selector-v1"


def _candidate_quotes(transcript: str) -> list[str]:
    return [quote for value in re.split(r"[。！？.!?\n]+", transcript)
            if len(quote := value.strip()[:120]) >= 10]


def _fixture_proposal(transcript: str) -> dict[str, str]:
    if "【模拟超时】" in transcript:
        raise TimeoutError
    if "【模拟错引】" in transcript:
        return {"decision": "verification", "quote": "这句话不在已保存的回答里"}

    for quote in _candidate_quotes(transcript):
        if any(word in quote for word in ("实现", "验证", "测试", "对照", "负责")):
            return {"decision": "verification", "quote": quote}
    return {"decision": "clarify"}


def _fixed(attempt: dict[str, Any], source: str, reason: str) -> dict[str, str]:
    return {"attempt_id": attempt["id"], "source": source, "mode": "fixed", "reason": reason}


def _resolve(attempt: dict[str, Any], proposal: dict[str, Any], source: str) -> dict[str, str]:
    result = _fixed(attempt, source, "invalid_evidence")

    if proposal.get("decision") == "clarify":
        return {
            **result, "mode": "clarify", "reason": "insufficient_evidence",
            "prompt": "能否选一个你亲自负责的改动，说说你具体做了什么？",
            "hint": "选择一项具体工作，说明你采取的行动。",
        }

    quote = proposal.get("quote", "")
    if (proposal.get("decision") != "verification" or not isinstance(quote, str)
            or not 10 <= len(quote) <= 120 or quote not in attempt["manual_transcript"]):
        return result
    return {
        **result, "mode": "anchored", "reason": "verification", "quote": quote,
        "prompt": "围绕这项工作，你会选择哪项可重跑的验证，怎样判定结果？",
        "hint": "说明输入、预期结果和一个能复跑的步骤。",
    }


def fixture_follow_up(attempt: dict[str, Any]) -> dict[str, str]:
    try:
        proposal = _fixture_proposal(attempt["manual_transcript"])
    except TimeoutError:
        return _fixed(attempt, "fixture", "timeout")
    return _resolve(attempt, proposal, "fixture")


class LocalModelFollowUp:
    def __init__(self, url: str, token: str, *, timeout_s: float = 4.0):
        parsed = urlsplit(validate_loopback_url(url, "RETEST_LLM_URL"))
        if not parsed.hostname or parsed.path or not token:
            raise ValueError("GPU follow-up experiment requires a loopback base URL and RETEST_LLM_TOKEN")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.token = token
        self.timeout_s = timeout_s
        self.slot = Lock()

    def __call__(self, attempt: dict[str, Any]) -> dict[str, str]:
        candidates = _candidate_quotes(attempt["manual_transcript"])
        if not candidates:
            return _resolve(attempt, {"decision": "clarify"}, "guard")
        quote = candidates[0]
        if not self.slot.acquire(blocking=False):
            return _fixed(attempt, "model", "unavailable")
        connection = HTTPConnection(self.host, self.port, timeout=self.timeout_s)
        try:
            connection.request(
                "POST", "/v1/project-follow-up", body=json.dumps({"text": quote}, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Retest-LLM-Token": self.token},
            )
            reply = connection.getresponse()
            if reply.status != 200:
                return _fixed(attempt, "model", "unavailable")
            raw = reply.read(4097)
            if len(raw) > 4096:
                return _fixed(attempt, "model", "invalid_evidence")
            payload = json.loads(raw)
        except TimeoutError:
            return _fixed(attempt, "model", "timeout")
        except (OSError, HTTPException):
            return _fixed(attempt, "model", "unavailable")
        except (ValueError, RecursionError):
            return _fixed(attempt, "model", "invalid_evidence")
        finally:
            connection.close()
            self.slot.release()
        if not isinstance(payload, dict) or payload.get("engine") != SELECTOR_ENGINE:
            return _fixed(attempt, "model", "invalid_evidence")
        result = _resolve(attempt, {"decision": payload.get("decision"), "quote": quote}, "model")
        return {**result, "engine": SELECTOR_ENGINE}


@lru_cache(maxsize=1)
def fixture_question_audio() -> bytes:
    """Produce a short tone for playback controls without a speech model."""
    sample_rate = 8000
    duration_seconds = 5
    pcm = b"".join(
        struct.pack("<h", round(1400 * math.sin(2 * math.pi * 440 * index / sample_rate)))
        for index in range(sample_rate * duration_seconds)
    )
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        audio.writeframes(pcm)
    return output.getvalue()
