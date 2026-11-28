from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PracticeAttemptInput(BaseModel):
    topic_id: str = Field(min_length=1, max_length=80)
    question_id: str = Field(min_length=1, max_length=100)
    manual_transcript: str = Field(default="", max_length=10000)
    self_score: int = Field(ge=0, le=2)
    note: str = Field(default="", max_length=2000)
    duration_ms: int = Field(default=0, ge=0, le=600000)


class SessionCreateInput(BaseModel):
    mode: Literal["quick", "standard"] = "quick"


class SessionAnswerInput(BaseModel):
    manual_transcript: str = Field(default="", max_length=10000)
    self_score: int = Field(ge=0, le=2)
    note: str = Field(default="", max_length=2000)
    duration_ms: int = Field(default=0, ge=0, le=600000)
    expected_revision: int = Field(ge=0)


class SessionAdvanceInput(BaseModel):
    expected_revision: int = Field(ge=0)
    use_evidence_follow_up: bool = False


class ReviewInput(BaseModel):
    resolved: bool = True


class ASRInvokeInput(BaseModel):
    attempt_id: str = Field(min_length=1, max_length=100)


class LLMInvokeInput(BaseModel):
    attempt_id: str = Field(min_length=1, max_length=100)


class TTSInvokeInput(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
