from __future__ import annotations

import json
import math
import os
import re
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

from interview_data_factory.asr_dispatch import MAX_QUEUE_TIMEOUT_MS, QUEUE_TIMEOUT_HEADER
from interview_data_factory.asr_router import read_validated_pcm
from interview_data_factory.local_sensevoice import ENGINE_VERSION as SENSEVOICE_VERSION
from interview_data_factory.common import sha256_file, utc_now
from interview_data_factory.asr_context_transport import CONTEXT_VERSION, context_wire_hash, effective_context_hash, encode_context_header, validate_wire_context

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
        self, audio_path: Path, request_id: str, *, segmented: bool = False, context: dict | None = None,
    ) -> dict[str, Any]: ...

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str, *, context: dict | None = None) -> dict[str, Any]: ...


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

    def transcribe(self, audio_path: Path, request_id: str, *, segmented: bool = False, context: dict | None = None) -> dict[str, Any]:
        self._unavailable()

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str, *, context: dict | None = None) -> dict[str, Any]:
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
            # The recognizer computes RMS and a digest for each actual segment.
            # Here we only need a well-formed, non-truncated recording.
            read_validated_pcm(output, max_seconds=max_seconds)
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
    if status in (408, 504):
        return ASRIntegrationError("asr_timeout", 504, "识别服务响应超时，可稍后重试", True)
    if status == 429:
        return ASRIntegrationError("asr_busy", 429, "本地识别任务已满，请稍后补转", True)
    if status == 413:
        return ASRIntegrationError("audio_too_long", 413, "当前自动转写仅支持30秒以内，请重录或手动填写")
    if status == 415:
        return ASRIntegrationError("asr_contract_error", 502, "识别服务不接受当前音频格式，请检查转码配置")
    if 300 <= status < 400:
        return ASRIntegrationError("asr_contract_error", 502, "识别服务返回了未支持的跳转")
    return ASRIntegrationError("asr_unavailable", 503, "本地识别服务暂时不可用，可稍后重试", True)


def _queue_snapshot(raw: Any) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    fields = ("active", "waiting", "max_waiting", "rejected")
    active, waiting, limit, rejected = (raw.get(key) for key in fields)
    if not all(type(raw.get(key)) is int for key in fields):
        return None
    if (active not in (0, 1) or not 0 <= waiting <= limit <= 8 or (waiting and not active)
            or not 0 <= rejected < 2**31):
        return None
    snapshot = {key: raw[key] for key in fields}
    expired = raw.get("expired")
    if type(expired) is int and 0 <= expired < 2**31:
        snapshot["expired"] = expired
    return snapshot


def _version_family(version: Any) -> str | None:
    # No model paths or arbitrary upstream strings should reach the browser.
    if version == SENSEVOICE_VERSION:
        return "sensevoice"
    if isinstance(version, str) and re.fullmatch(
            r"faster-whisper-(?:cpu|cuda)-(?:float16|int8_float16|float32|int8)-context-v[23]", version):
        return "whisper"
    return None


class LocalHTTPASRAdapter:
    def __init__(self, base_url: str, runtime_dir: Path, timeout_s: float = 360.0, *, expected: str | None = None):
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.path not in {"", "/"}:
            raise ValueError("ASR adapter requires a loopback HTTP origin")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.runtime_dir = runtime_dir
        self.timeout_s = timeout_s
        self.expected = expected

    def _recording_id(self, audio_path: Path) -> str:
        # Preserve legacy Whisper IDs and bind new SenseVoice retries to their own engine.
        prefix = "sensevoice" if self.expected == "sensevoice" else "retest"
        return f"{prefix}-{sha256_file(audio_path)[:24]}"

    def transcribe(self, audio_path: Path, request_id: str, *, segmented: bool = False, context: dict | None = None) -> dict[str, Any]:
        if context is not None:
            context = validate_wire_context(context)
            self._check_context_ready()
        segment_id = self._recording_id(audio_path)
        limit = MAX_SEGMENTED_SECONDS if segmented else MAX_SEGMENT_SECONDS
        wav_bytes = _prepare_wav(audio_path, self.runtime_dir, limit)
        if segmented:
            return self._transcribe_segments(wav_bytes, segment_id, request_id, **({"context": context} if context is not None else {}))
        return self._transcribe_wav(wav_bytes, segment_id, request_id, self.timeout_s, **({"context": context} if context is not None else {}))

    def retry_segment(self, audio_path: Path, request_id: str, segment_id: str, *, context: dict | None = None) -> dict[str, Any]:
        if context is not None:
            context = validate_wire_context(context)
            self._check_context_ready()
        prefix = self._recording_id(audio_path) + "-"
        if not segment_id.startswith(prefix):
            raise ASRIntegrationError("asr_segment_mismatch", 400, "待补转片段与原录音不匹配")
        wav_bytes = _prepare_wav(audio_path, self.runtime_dir, MAX_SEGMENTED_SECONDS)
        for index, clip in enumerate(split_wav(wav_bytes), start=1):
            if f"{prefix}{index}" == segment_id:
                self._check_retry_ready()
                timing = {"start_ms": clip.start_ms, "end_ms": clip.end_ms}
                result = self._transcribe_wav(clip.wav_bytes, segment_id, request_id, self.timeout_s,
                                              require_idle=True, **({"context": context} if context is not None else {}), **timing)
                return {**result, **timing}
        raise ASRIntegrationError("asr_segment_mismatch", 400, "原录音没有这个待补转片段")

    def _health(self, timeout: float = 5) -> dict[str, Any] | None:
        connection = HTTPConnection(self.host, self.port, timeout=min(timeout, self.timeout_s))
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            raw = response.read(4097)
            health = json.loads(raw) if len(raw) <= 4096 else None
            if response.status == 200 and isinstance(health, dict) and health.get("status") == "ready":
                return health
        except (OSError, HTTPException, ValueError, RecursionError):
            pass
        finally:
            connection.close()
        return None

    def probe(self) -> dict[str, Any]:
        health = self._health(timeout=1)
        if health is None:
            return {"ready": False, "status": "unavailable", "message": "识别服务忙或未就绪，请稍后刷新"}
        version = health.get("router_version")
        if self.expected and _version_family(version) != self.expected:
            return {"ready": False, "status": "unavailable", "message": "识别模型与配置不一致"}
        if version == "fixture-v1":
            return {"ready": False, "status": "fixture", "version": version,
                    "message": "合成演示返回固定草稿，未加载识别模型"}
        capabilities = health.get("capabilities")
        context = isinstance(capabilities, dict) and capabilities.get("asr_context") == CONTEXT_VERSION
        result = {"ready": True, "status": "ready",
                  "message": "本地识别接口已就绪" + ("，支持简历术语对照" if context else "，未声明术语增强能力")}
        if _version_family(version) == "sensevoice":
            result["message"] = "自动识别语言，使用本机 CPU"
        if _version_family(version) or version == "cascade-v1":
            result["version"] = version
        queue = _queue_snapshot(health.get("queue"))
        if queue is not None:
            result["queue"] = queue
        metrics = health.get("recent")
        if isinstance(metrics, dict):
            samples, failed, fallbacks = (metrics.get(k) for k in ("samples", "failed", "fallbacks"))
            p50, p95 = metrics.get("p50_ms"), metrics.get("p95_ms")
            if (all(type(x) is int for x in (samples, failed, fallbacks))
                    and 1 <= samples <= 100 and 0 <= failed <= samples and 0 <= fallbacks <= samples
                    and all(type(x) in (int, float) and 0 <= x <= 3_600_000 and math.isfinite(x) for x in (p50, p95))
                    and p50 <= p95):
                result["recent"] = {"samples": samples, "p50_ms": p50, "p95_ms": p95,
                                    "failed": failed, "fallbacks": fallbacks}
                waits = [metrics.get(key) for key in ("queue_p50_ms", "queue_p95_ms")]
                if (queue is not None and all(type(n) in (int, float) and 0 <= n <= 3_600_000
                                              and math.isfinite(n) for n in waits) and waits[0] <= waits[1]):
                    result["recent"].update(queue_p50_ms=waits[0], queue_p95_ms=waits[1])
                counters = {key: metrics.get(key) for key in
                            ("encoder_calls", "encoder_reuses", "feature_reuses", "language_reuses")}
                if all(type(n) is int and 0 <= n <= 10000 * samples for n in counters.values()):
                    result["recent"].update(counters)
        return result

    def _check_context_ready(self) -> None:
        health = self._health()
        capabilities = health.get("capabilities") if health else None
        if isinstance(capabilities, dict) and capabilities.get("asr_context") == CONTEXT_VERSION:
            return
        raise ASRIntegrationError("asr_context_unsupported", 409, "当前识别服务未声明支持简历术语，请切换上下文识别服务或关闭术语增强")

    def _check_retry_ready(self) -> None:
        # Legacy probes serialize with inference. Concurrent probes must
        # explicitly report an idle model and the POST must check again.
        health = self._health()
        if health is not None:
            queue = _queue_snapshot(health.get("queue"))
            if "queue" not in health or (queue is not None and not queue["active"]):
                return
        raise ASRIntegrationError("asr_retry_pending", 503, "识别服务可能仍在处理上一段，请稍后补转", True)

    def _transcribe_segments(self, wav_bytes: bytes, recording_id: str, request_id: str, *, context: dict | None = None) -> dict[str, Any]:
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
                        clip.wav_bytes, segment_id, part_request_id, remaining,
                        **({"context": context} if context is not None else {}), **timing,
                    )
                except ASRIntegrationError as exc:
                    part = {
                        "segment_id": segment_id, "request_id": part_request_id,
                        "status": "failed", "text": "", "language_guess": "unknown", "needs_review": True,
                        "error": {"code": exc.code, "message": exc.message, "retryable": exc.retryable},
                    }
                    skip_remaining = exc.delivery_uncertain or exc.code in {"asr_timeout", "asr_busy"}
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
        result = {
            "segment_id": recording_id, "request_id": request_id, "status": status,
            "text": "\n".join(lines), "language_guess": "mixed" if len(languages) > 1 else next(iter(languages), "unknown"),
            "needs_review": any(part["needs_review"] for part in segments),
            "duration_ms": segments[-1]["end_ms"], "segments": segments,
        }
        versions = {part["engine_version"] for part in segments if part.get("engine_version")}
        if len(versions) > 1:
            raise ASRIntegrationError("asr_engine_mismatch", 502, "分段识别的模型不一致，请重新转写")
        if versions:
            result["engine_version"] = versions.pop()
        if context is not None:
            completed_speech = [part for part in segments if part["status"] == "ok"]
            decisions = [part.get("context_decision") for part in completed_speech]
            aggregate_decision = "context_decode_failed_keep_unbiased" if "context_decode_failed_keep_unbiased" in decisions else (
                "empty_effective_term_list" if decisions and all(reason == "empty_effective_term_list" for reason in decisions) else "segmented")
            result.update(context_applied=bool(completed_speech) and all(part.get("context_applied") is True for part in completed_speech),
                          context_hash=context["profile_hash"], context_version=CONTEXT_VERSION,
                          context_language_policy=context["language_policy"], context_wire_hash=context_wire_hash(context),
                          context_effective_hash=effective_context_hash(context),
                          context_decision="silence_gate" if status == "silence" else aggregate_decision,
                          context_decode_performed=any(part.get("context_decode_performed", part.get("context_applied", False)) for part in segments))
            if completed_speech and all(part.get("selected_candidate") == "baseline" for part in completed_speech):
                result["selected_candidate"] = "baseline"
        return result

    def _transcribe_wav(
        self, wav_bytes: bytes, segment_id: str, request_id: str, timeout: float,
        *, start_ms: int = 0, end_ms: int | None = None, context: dict | None = None, require_idle: bool = False,
    ) -> dict[str, Any]:
        if not 0 < len(wav_bytes) <= 1024 * 1024:
            raise ASRIntegrationError("audio_too_long", 413, "录音超过单段识别大小限制")
        metadata = {"segment_id": segment_id, "request_id": request_id, "start_ms": start_ms}
        if end_ms is not None:
            metadata["end_ms"] = end_ms
        query = urlencode(metadata)
        if not math.isfinite(timeout) or timeout < .001:
            raise _upstream_error(504)
        connection = HTTPConnection(self.host, self.port, timeout=timeout)
        # Segmented answers pass the remaining time for this particular clip.
        budget_ms = int(min(timeout * 1000, MAX_QUEUE_TIMEOUT_MS))
        headers = {"Content-Type": "audio/wav", "Content-Length": str(len(wav_bytes)),
                   QUEUE_TIMEOUT_HEADER: str(budget_ms)}
        if require_idle:
            headers["X-ASR-Require-Idle"] = "1"
        if context is not None:
            headers["X-ASR-Context"] = encode_context_header(context)
        try:
            connection.request(
                "POST", "/v1/transcribe/wav?" + query, wav_bytes,
                headers,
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
        if status == 429 and require_idle:
            raise ASRIntegrationError("asr_retry_pending", 503, "识别服务正在处理其他片段，请稍后补转", True)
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
        version = payload.get("router_version")
        if self.expected and _version_family(version) != self.expected:
            raise ASRIntegrationError("asr_engine_mismatch", 502, "识别模型与选择不一致，未接收草稿")
        silence_gate = (payload.get("status") == "silence" and payload.get("context_applied") is False
                        and payload.get("context_decision") == "silence_gate"
                        and context is not None and payload.get("context_wire_hash") == context_wire_hash(context))
        safe_unbiased_fallback = (payload.get("status") == "ok" and payload.get("context_applied") is False
            and payload.get("context_decode_performed") is False
            and payload.get("context_decision") in {"context_decode_failed_keep_unbiased", "empty_effective_term_list"})
        if context is not None and ((payload.get("context_applied") is not True and not silence_gate and not safe_unbiased_fallback)
                or payload.get("context_hash") != context["profile_hash"]
                or payload.get("context_version") != CONTEXT_VERSION
                or payload.get("context_wire_hash") != context_wire_hash(context)):
            raise ASRIntegrationError("asr_context_not_applied", 502, "识别服务没有确认应用本次术语，未接收该草稿", True)
        if context is not None and payload.get("context_wire_hash") is not None and payload["context_wire_hash"] != context_wire_hash(context):
            raise ASRIntegrationError("asr_context_not_applied", 502, "识别服务确认的术语或语言策略与本次请求不同", True)
        if context is not None and payload.get("context_effective_hash") is not None and payload["context_effective_hash"] != effective_context_hash(context):
            raise ASRIntegrationError("asr_context_not_applied", 502, "识别服务确认的有效词表与本次请求不同", True)
        result_status = payload.get("status")
        if result_status not in {"ok", "silence"}:
            raise ASRIntegrationError("asr_unavailable", 503, "本地识别服务未能生成草稿", True)
        text = payload.get("text")
        if not isinstance(text, str) or (result_status == "ok" and not text.strip()):
            raise ASRIntegrationError("asr_invalid_response", 502, "识别服务返回了空白或无效草稿")
        if result_status == "silence":
            text = ""
        result = {
            "request_id": request_id,
            "segment_id": segment_id,
            "status": result_status,
            "text": text,
            "language_guess": payload.get("language_guess") if isinstance(payload.get("language_guess"), str) else "unknown",
            "needs_review": bool(payload.get("needs_review", False)),
        }
        if _version_family(version):
            result["engine_version"] = version
        if context is not None:
            result.update(context_applied=payload.get("context_applied") is True, context_hash=context["profile_hash"], context_version=CONTEXT_VERSION,
                          context_language_policy=context["language_policy"], context_wire_hash=context_wire_hash(context))
            result["context_effective_hash"] = effective_context_hash(context)
            for field in ("context_decision", "context_decode_performed", "context_decode_attempted", "selected_candidate"):
                if field in payload:
                    result[field] = payload[field]
        return result


class ModelRegistry:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.asr: ASRAdapter = (
            LocalHTTPASRAdapter(settings.asr_url, settings.runtime_dir, settings.asr_timeout_s,
                                expected="whisper" if settings.sensevoice_url else None)
            if settings.asr_url else UnavailableModelAdapter("asr")
        )
        self.sensevoice = (
            LocalHTTPASRAdapter(settings.sensevoice_url, settings.runtime_dir, settings.asr_timeout_s,
                                expected="sensevoice") if settings.sensevoice_url else None
        )
        self.llm: LLMAdapter = UnavailableModelAdapter("llm", bool(settings.llm_url))
        self.tts: TTSAdapter = UnavailableModelAdapter("tts", bool(settings.tts_url))

    def draft_adapter(self, engine: str | None, *, with_context: bool, retry_id: str | None) -> ASRAdapter:
        if engine is None and self.sensevoice and not with_context:
            # Old saved segments were created with Whisper. Never mix recognition engines on retry.
            engine = "whisper" if retry_id and retry_id.startswith("retest-") else "sensevoice"
        if engine == "sensevoice":
            if not self.sensevoice:
                raise ASRIntegrationError("asr_engine_unavailable", 503, "尚未启动 SenseVoice")
            if with_context:
                raise ASRIntegrationError("asr_context_unsupported", 409, "术语增强需要选择 Whisper")
            return self.sensevoice
        if engine not in (None, "whisper"):
            raise ASRIntegrationError("asr_engine_unavailable", 400, "无法使用所选模型")
        return self.asr

    def status(self, *, probe_asr: bool = False) -> dict[str, Any]:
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
        if probe_asr and isinstance(self.asr, LocalHTTPASRAdapter):
            capabilities[0].update(self.asr.probe(), checked_at=utc_now())
        if self.sensevoice:
            capabilities[0]["purpose"] = "Whisper"
            other = {"capability": "asr_sensevoice", "kind": "asr", "purpose": "SenseVoice Small",
                     "setting": "RETEST_SENSEVOICE_URL", "configured": True, "ready": False,
                     "status": "configured_unverified", "message": "等待本机检查"}
            if probe_asr:
                other.update(self.sensevoice.probe(), checked_at=utc_now())
            capabilities.insert(1, other)
        return {
            "mode": "loopback_model_experiment" if self.settings.agent_model_experiment else "local_only",
            "capabilities": capabilities,
            "contracts": {
                "asr": "transcribe(audio_path, request_id) -> editable draft with review status",
                "llm": "follow_up/evaluate(attempt, request_id) -> structured evidence result",
                "tts": "synthesize(text, request_id) -> local audio asset and timing",
            },
        }
