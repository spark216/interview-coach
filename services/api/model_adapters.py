from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import wave
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

from interview_data_factory.asr_router import inspect_wav
from interview_data_factory.common import sha256_file

from .audio_segments import MAX_SEGMENT_SECONDS, MAX_SEGMENTED_SECONDS, split_wav
from .settings import PROJECT_ROOT, Settings


class ModelUnavailable(RuntimeError):
    def __init__(self, capability: str, configured: bool):
        self.capability = capability
        self.code = "model_not_ready" if configured else "model_not_configured"
        super().__init__(self.code)


class ASRIntegrationError(RuntimeError):
    def __init__(
        self, code: str, status: int, message: str, retryable: bool = False, *, delivery_uncertain: bool = False,
    ):
        self.code = code
        self.status = status
        self.message = message
        self.retryable = retryable
        self.delivery_uncertain = delivery_uncertain
        super().__init__(code)


class ASRAdapter(Protocol):
    def transcribe(
        self, audio_path: Path, request_id: str, *, segmented: bool = False,
    ) -> dict[str, Any]: ...

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str) -> dict[str, Any]: ...


class LLMAdapter(Protocol):
    def follow_up(self, attempt: dict[str, Any], request_id: str) -> dict[str, Any]: ...

    def evaluate(self, attempt: dict[str, Any], request_id: str) -> dict[str, Any]: ...


class TTSAdapter(Protocol):
    def synthesize(self, text: str, request_id: str) -> dict[str, Any]: ...


class UnavailableModelAdapter:
    """Explicit failure contract; no fake transcript, question, score or audio."""

    def __init__(self, capability: str, configured: bool = False):
        self.capability = capability
        self.configured = configured

    def _unavailable(self) -> None:
        raise ModelUnavailable(self.capability, self.configured)

    def transcribe(self, audio_path: Path, request_id: str, *, segmented: bool = False) -> dict[str, Any]:
        self._unavailable()

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str) -> dict[str, Any]:
        self._unavailable()

    def follow_up(self, attempt: dict[str, Any], request_id: str) -> dict[str, Any]:
        self._unavailable()

    def evaluate(self, attempt: dict[str, Any], request_id: str) -> dict[str, Any]:
        self._unavailable()

    def synthesize(self, text: str, request_id: str) -> dict[str, Any]:
        self._unavailable()


def _ffmpeg_path() -> str:
    configured = os.environ.get("FFMPEG")
    if configured:
        return configured
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    for candidate in sorted(PROJECT_ROOT.glob(".tools/ffmpeg/**/bin/ffmpeg.exe")):
        return str(candidate.resolve())
    for candidate in sorted(PROJECT_ROOT.glob(".tools/ffmpeg/**/bin/ffmpeg")):
        return str(candidate.resolve())
    raise ASRIntegrationError("ffmpeg_unavailable", 500, "本机缺少音频转码工具")


def _prepare_wav(audio_path: Path, runtime_dir: Path, max_seconds: int) -> bytes:
    if not audio_path.is_file():
        raise ASRIntegrationError("invalid_audio", 400, "没有找到可识别的录音")
    temporary_root = runtime_dir / "asr_tmp"
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temporary_root) as temporary:
        output = Path(temporary) / "segment.wav"
        # Decode one extra millisecond so the duration check can still detect overlong input.
        command = [
            _ffmpeg_path(), "-nostdin", "-protocol_whitelist", "file,pipe",
            "-hide_banner", "-loglevel", "error", "-n", "-i", str(audio_path),
            "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
            "-c:a", "pcm_s16le", "-t", f"{max_seconds}.001", "-f", "wav", str(output),
        ]
        try:
            result = subprocess.run(command, capture_output=True, timeout=60, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ASRIntegrationError("asr_timeout", 504, "音频转码超时，可稍后重试", True) from exc
        if result.returncode != 0 or not output.is_file():
            raise ASRIntegrationError("invalid_audio", 400, "无法解码这段录音，请重新录制")
        try:
            with wave.open(str(output), "rb") as wav:
                duration_s = wav.getnframes() / wav.getframerate()
            if duration_s > max_seconds:
                raise ASRIntegrationError(
                    "audio_too_long", 413, f"本次自动转写最多支持 {max_seconds} 秒，请重录或手动填写"
                )
            inspect_wav(output, max_seconds=max_seconds)
        except ASRIntegrationError:
            raise
        except (OSError, EOFError, wave.Error, ValueError) as exc:
            raise ASRIntegrationError("invalid_audio", 400, "录音格式或时长不符合识别要求") from exc
        wav_bytes = output.read_bytes()
    return wav_bytes


def _upstream_error(status: int) -> ASRIntegrationError:
    if status == 400:
        return ASRIntegrationError("asr_invalid_segment", 400, "录音片段或参数不符合识别要求")
    if status == 403:
        return ASRIntegrationError("asr_loopback_rejected", 503, "本地识别服务拒绝了转发请求", True)
    if status == 408:
        return ASRIntegrationError("asr_timeout", 504, "识别服务响应超时，可稍后重试", True)
    if status == 413:
        return ASRIntegrationError("audio_too_long", 413, "当前自动转写仅支持30秒以内，请重录或手动填写")
    if status == 415:
        return ASRIntegrationError("asr_contract_error", 502, "识别服务不接受当前音频格式，请检查转码配置")
    if 300 <= status < 400:
        return ASRIntegrationError("asr_contract_error", 502, "识别服务返回了未支持的跳转")
    return ASRIntegrationError("asr_unavailable", 503, "本地识别服务暂时不可用，可稍后重试", True)


class LocalHTTPASRAdapter:
    def __init__(self, base_url: str, runtime_dir: Path, timeout_s: float = 360.0):
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.path not in {"", "/"}:
            raise ValueError("ASR adapter requires a loopback HTTP origin")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.runtime_dir = runtime_dir
        self.timeout_s = timeout_s

    def transcribe(self, audio_path: Path, request_id: str, *, segmented: bool = False) -> dict[str, Any]:
        segment_id = f"retest-{sha256_file(audio_path)[:24]}"
        limit = MAX_SEGMENTED_SECONDS if segmented else MAX_SEGMENT_SECONDS
        wav_bytes = _prepare_wav(audio_path, self.runtime_dir, limit)
        if segmented:
            return self._transcribe_segments(wav_bytes, segment_id, request_id)
        return self._transcribe_wav(wav_bytes, segment_id, request_id, self.timeout_s)

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str) -> dict[str, Any]:
        prefix = f"retest-{sha256_file(audio_path)[:24]}-"
        if not segment_id.startswith(prefix):
            raise ASRIntegrationError("asr_segment_mismatch", 400, "待补转片段与原录音不匹配")
        wav_bytes = _prepare_wav(audio_path, self.runtime_dir, MAX_SEGMENTED_SECONDS)
        for index, clip in enumerate(split_wav(wav_bytes), start=1):
            if f"{prefix}{index}" == segment_id:
                self._check_retry_ready()
                timing = {"start_ms": clip.start_ms, "end_ms": clip.end_ms}
                result = self._transcribe_wav(clip.wav_bytes, segment_id, request_id, self.timeout_s, **timing)
                return {**result, **timing}
        raise ASRIntegrationError("asr_segment_mismatch", 400, "原录音没有这个待补转片段")

    def _check_retry_ready(self) -> None:
        # The loopback service handles one request at a time, including this probe.
        connection = HTTPConnection(self.host, self.port, timeout=min(5, self.timeout_s))
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            health = json.loads(response.read(4096))
            if response.status == 200 and isinstance(health, dict) and health.get("status") == "ready":
                return
        except (OSError, HTTPException, ValueError):
            pass
        finally:
            connection.close()
        raise ASRIntegrationError("asr_retry_pending", 503, "识别服务可能仍在处理上一段，请稍后补转", True)

    def _transcribe_segments(self, wav_bytes: bytes, recording_id: str, request_id: str) -> dict[str, Any]:
        deadline = monotonic() + self.timeout_s
        segments = []
        skip_remaining = False
        for index, clip in enumerate(split_wav(wav_bytes), start=1):
            segment_id = f"{recording_id}-{index}"
            part_request_id = f"{request_id}-{index}"
            timing = {"start_ms": clip.start_ms, "end_ms": clip.end_ms}
            remaining = deadline - monotonic()
            if skip_remaining or remaining <= 0:
                part = {
                    "segment_id": segment_id, "request_id": part_request_id,
                    "status": "not_attempted", "text": "", "language_guess": "unknown",
                    "needs_review": True, "error": {"code": "asr_batch_stopped"},
                }
            else:
                try:
                    part = self._transcribe_wav(
                        clip.wav_bytes, segment_id, part_request_id, remaining, **timing,
                    )
                except ASRIntegrationError as exc:
                    part = {
                        "segment_id": segment_id, "request_id": part_request_id,
                        "status": "failed", "text": "", "language_guess": "unknown", "needs_review": True,
                        "error": {"code": exc.code, "message": exc.message, "retryable": exc.retryable},
                    }
                    skip_remaining = exc.delivery_uncertain or exc.code == "asr_timeout"
            segments.append({**part, **timing})

        recognized = [part for part in segments if part["status"] == "ok"]
        has_gaps = any(part["status"] in {"failed", "not_attempted"} for part in segments)
        if has_gaps:
            status = "partial" if any(part["status"] in {"ok", "silence"} for part in segments) else "failed"
        else:
            status = "ok" if recognized else "silence"
        languages = {part["language_guess"] for part in recognized} - {"unknown"}
        lines = []
        if status in {"ok", "partial"}:
            for part in segments:
                if part["status"] == "ok":
                    lines.append(part["text"])
                elif part["status"] != "silence":
                    lines.append(f"[待补转 {part['start_ms']}–{part['end_ms']} ms]")
        return {
            "segment_id": recording_id, "request_id": request_id, "status": status,
            "text": "\n".join(lines), "language_guess": "mixed" if len(languages) > 1 else next(iter(languages), "unknown"),
            "needs_review": any(part["needs_review"] for part in segments),
            "duration_ms": segments[-1]["end_ms"], "segments": segments,
        }

    def _transcribe_wav(
        self, wav_bytes: bytes, segment_id: str, request_id: str, timeout: float,
        *, start_ms: int = 0, end_ms: int | None = None,
    ) -> dict[str, Any]:
        if not 0 < len(wav_bytes) <= 1024 * 1024:
            raise ASRIntegrationError("audio_too_long", 413, "录音超过单段识别大小限制")
        metadata = {"segment_id": segment_id, "request_id": request_id, "start_ms": start_ms}
        if end_ms is not None:
            metadata["end_ms"] = end_ms
        query = urlencode(metadata)
        connection = HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            connection.request(
                "POST", "/v1/transcribe/wav?" + query, wav_bytes,
                {"Content-Type": "audio/wav", "Content-Length": str(len(wav_bytes))},
            )
            response = connection.getresponse()
            status = response.status
            raw = response.read(2 * 1024 * 1024 + 1)
        except (socket.timeout, TimeoutError) as exc:
            raise ASRIntegrationError(
                "asr_timeout", 504, "识别服务响应超时，可稍后重试", True, delivery_uncertain=True,
            ) from exc
        except (OSError, HTTPException) as exc:
            raise ASRIntegrationError(
                "asr_unavailable", 503, "无法连接本地识别服务，可稍后重试", True, delivery_uncertain=True,
            ) from exc
        finally:
            connection.close()
        if status != 200:
            raise _upstream_error(status)
        if len(raw) > 2 * 1024 * 1024:
            raise ASRIntegrationError("asr_invalid_response", 502, "识别服务返回了过大的响应")
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ASRIntegrationError("asr_invalid_response", 502, "识别服务返回了无效响应") from exc
        if not isinstance(payload, dict):
            raise ASRIntegrationError("asr_invalid_response", 502, "识别服务返回了无效响应")
        if payload.get("request_id") != request_id or payload.get("segment_id") != segment_id:
            raise ASRIntegrationError("asr_invalid_response", 502, "识别结果与本次录音不匹配")
        result_status = payload.get("status")
        if result_status not in {"ok", "silence"}:
            raise ASRIntegrationError("asr_unavailable", 503, "本地识别服务未能生成草稿", True)
        text = payload.get("text")
        if not isinstance(text, str) or (result_status == "ok" and not text.strip()):
            raise ASRIntegrationError("asr_invalid_response", 502, "识别服务返回了空白或无效草稿")
        if result_status == "silence":
            text = ""
        return {
            "request_id": request_id,
            "segment_id": segment_id,
            "status": result_status,
            "text": text,
            "language_guess": payload.get("language_guess") if isinstance(payload.get("language_guess"), str) else "unknown",
            "needs_review": bool(payload.get("needs_review", False)),
        }


class ModelRegistry:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.asr: ASRAdapter = (
            LocalHTTPASRAdapter(settings.asr_url, settings.runtime_dir, settings.asr_timeout_s)
            if settings.asr_url else UnavailableModelAdapter("asr")
        )
        self.llm: LLMAdapter = UnavailableModelAdapter("llm", bool(settings.llm_url))
        self.tts: TTSAdapter = UnavailableModelAdapter("tts", bool(settings.tts_url))

    def status(self) -> dict[str, Any]:
        capabilities = []
        for capability, url, env_name, purpose in (
            ("asr", self.settings.asr_url, "RETEST_ASR_URL", "语音转写"),
            ("llm", self.settings.llm_url, "RETEST_LLM_URL", "追问与评估"),
            ("tts", self.settings.tts_url, "RETEST_TTS_URL", "面试官语音"),
        ):
            configured = bool(url)
            capabilities.append({
                "capability": capability,
                "purpose": purpose,
                "configured": configured,
                "ready": False,
                "status": "configured_unverified" if configured else "not_configured",
                "setting": env_name,
                "message": (
                    "已配置本地识别服务，结果以实际转写为准" if configured and capability == "asr"
                    else "GPU 追问实验已配置，在标准模拟的项目题中验证结果"
                    if capability == "llm" and self.settings.agent_model_experiment
                    else "已配置 GPU 实验的项目题朗读，题面仍可阅读"
                    if capability == "tts" and configured and self.settings.agent_model_experiment
                    else "已预留本地地址，模型结果尚未验证" if configured
                    else "本地模型尚未接入"
                ),
            })
        return {
            "mode": "loopback_model_experiment" if self.settings.agent_model_experiment else "local_only",
            "capabilities": capabilities,
            "contracts": {
                "asr": "transcribe(audio_path, request_id) -> editable draft with review status",
                "llm": "follow_up/evaluate(attempt, request_id) -> structured evidence result",
                "tts": "synthesize(text, request_id) -> local audio asset and timing",
            },
        }
