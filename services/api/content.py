from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any


SEED_PATH = Path(__file__).resolve().parent / "seed" / "retest.json"
DEMO_SEED_PATH = SEED_PATH.with_name("demo.json")


class ContentNotFound(LookupError):
    pass


class ContentLibrary:
    def __init__(self, path: Path = SEED_PATH):
        self.data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        self.topics = {topic["id"]: topic for topic in self.data["topics"]}
        self.questions: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for topic in self.data["topics"]:
            for question in topic["questions"]:
                self.questions[question["id"]] = (topic, question)

    def list_topics(self) -> list[dict[str, Any]]:
        return self.data["topics"]

    def topic(self, topic_id: str) -> dict[str, Any]:
        try:
            return self.topics[topic_id]
        except KeyError as exc:
            raise ContentNotFound("topic_not_found") from exc

    def question(self, question_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            return self.questions[question_id]
        except KeyError as exc:
            raise ContentNotFound("question_not_found") from exc

    def validate_topic_question(self, topic_id: str, question_id: str) -> None:
        topic, _ = self.question(question_id)
        if topic["id"] != topic_id:
            raise ContentNotFound("question_topic_mismatch")

    def session_question_ids(self, mode: str) -> list[str]:
        try:
            return list(self.data["session_modes"][mode])
        except KeyError as exc:
            raise ContentNotFound("session_mode_not_found") from exc


@lru_cache(maxsize=1)
def get_library(profile: str = "") -> ContentLibrary:
    if profile not in {"", "demo"}:
        raise ValueError("RETEST_CONTENT_PROFILE must be empty or demo")
    path = DEMO_SEED_PATH if profile == "demo" or not SEED_PATH.is_file() else SEED_PATH
    return ContentLibrary(path)
