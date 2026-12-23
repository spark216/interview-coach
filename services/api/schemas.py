from __future__ import annotations

from typing import Annotated, Literal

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


class ASRTermCandidateInput(BaseModel):
    model_config = {"extra": "forbid"}
    term: str = Field(min_length=1, max_length=64)
    source: Literal["resume", "question"]
    evidence: str = Field(min_length=1, max_length=400)
    parent: str | None = Field(default=None, max_length=64)
    aliases: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=16)


class ASRContextInput(BaseModel):
    model_config = {"extra": "forbid"}
    resume_text: str = Field(default="", max_length=24000)
    question_text: str = Field(default="", max_length=1000)
    confirmed_terms: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(default_factory=list, max_length=32)
    llm_candidates: list[ASRTermCandidateInput] = Field(default_factory=list, max_length=32)
    language_policy: Literal["auto", "en", "zh"] = "auto"


class LLMInvokeInput(BaseModel):
    attempt_id: str = Field(min_length=1, max_length=100)


class TTSInvokeInput(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
