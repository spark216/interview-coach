from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def validate_loopback_url(value: str, setting_name: str) -> str:
    if not value:
        return ""
    parsed = urlsplit(value)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(f"{setting_name} must be a local HTTP URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"{setting_name} cannot contain credentials, query or fragment")
    return value.rstrip("/")


@dataclass(frozen=True)
class Settings:
    runtime_dir: Path
    api_token: str
    asr_url: str = ""
    llm_url: str = ""
    tts_url: str = ""
    max_audio_bytes: int = 20 * 1024 * 1024
    asr_timeout_s: float = 360.0
    content_profile: str = ""
    agent_fixture: bool = False
    agent_model_experiment: bool = False
    llm_token: str = field(default="", repr=False)
    tts_token: str = field(default="", repr=False)
    follow_up_policy: str = "v1"
    term_agent_url: str = ""
    term_agent_token: str = field(default="", repr=False)
    noise_lab_dir: Path | None = None
    sensevoice_url: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        runtime_dir = Path(os.environ.get("INTERVIEW_RUNTIME_DIR", PROJECT_ROOT / ".runtime" / "retest_mvp")).resolve()
        runtime_dir.mkdir(parents=True, exist_ok=True)
        token = os.environ.get("INTERVIEW_API_TOKEN", "")
        if not token:
            token_path = runtime_dir / "api-token"
            if token_path.exists():
                token = token_path.read_text(encoding="utf-8").strip()
            if not token:
                token = secrets.token_urlsafe(32)
                token_path.write_text(token, encoding="utf-8")
        return cls(
            runtime_dir=runtime_dir,
            api_token=token,
            asr_url=validate_loopback_url(os.environ.get("RETEST_ASR_URL", ""), "RETEST_ASR_URL"),
            sensevoice_url=validate_loopback_url(os.environ.get("RETEST_SENSEVOICE_URL", ""), "RETEST_SENSEVOICE_URL"),
            llm_url=validate_loopback_url(os.environ.get("RETEST_LLM_URL", ""), "RETEST_LLM_URL"),
            tts_url=validate_loopback_url(os.environ.get("RETEST_TTS_URL", ""), "RETEST_TTS_URL"),
            asr_timeout_s=float(os.environ.get("RETEST_ASR_TIMEOUT_S", "360")),
            content_profile=os.environ.get("RETEST_CONTENT_PROFILE", ""),
            agent_fixture=os.environ.get("RETEST_AGENT_FIXTURE") == "1",
            agent_model_experiment=os.environ.get("RETEST_AGENT_MODEL_EXPERIMENT") == "1",
            llm_token=os.environ.get("RETEST_LLM_TOKEN", ""),
            tts_token=os.environ.get("RETEST_TTS_TOKEN", ""),
            follow_up_policy=os.environ.get("RETEST_AGENT_FOLLOW_UP_POLICY", "v1"),
            term_agent_url=validate_loopback_url(os.environ.get("RETEST_TERM_AGENT_URL", ""), "RETEST_TERM_AGENT_URL"),
            term_agent_token=os.environ.get("RETEST_TERM_AGENT_TOKEN", ""),
            noise_lab_dir=Path(os.environ["RETEST_NOISE_LAB_DIR"]).resolve()
            if os.environ.get("RETEST_NOISE_LAB_DIR") else None,
        )
