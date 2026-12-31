"""Offline, auditable ASR cascade. No reference labels enter production routing."""
from __future__ import annotations

import array
import contextlib
import json
import math
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any
from uuid import uuid4

from .common import ensure_local_path, sha256_file, utc_now

ROUTER_VERSION = "cascade-v1"
POLICY = {"version": ROUTER_VERSION, "max_segment_s": 30, "min_lid_tokens": 3,
          "min_agreement_score": 0.8, "silence_rms": 0.0,
          "uncertain_policy": "dual_review_prefer_paraformer_unless_english_only",
          "lid": "sensevoice_auto_tag_and_transcript_script_agreement"}
_TAG = re.compile(r"<\|([^|]+)\|>")
_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_LATIN = re.compile(r"[A-Za-z]+")


def language_evidence(prediction: dict[str, Any]) -> dict[str, Any]:
    """Agreement is a routing heuristic, NOT a calibrated acoustic probability."""
    text = prediction["text"]
    tags = _TAG.findall(prediction["raw_text"])
    tag = next((t for t in tags if t in {"en", "zh", "ja", "ko", "yue", "nospeech"}), None)
    chinese, english = len(_CJK.findall(text)), len(_LATIN.findall(text))
    guess = "mixed" if chinese and english else "zh" if chinese else "en" if english else "unknown"
    enough = chinese + english >= POLICY["min_lid_tokens"]
    agrees = (tag == guess or (guess == "mixed" and tag in {"en", "zh"})) and enough
    posterior = prediction.get("confidence")
    low_score = posterior is not None and posterior < 0.5
    return {"language": guess, "model_language_tag": tag, "cjk_characters": chinese,
            "latin_words": english, "agreement_score": 1.0 if agrees else 0.0,
            "confidence": posterior, "confidence_kind": "model_score_if_available_not_calibrated",
            "uncertain": not agrees or low_score,
            "reason": "low_model_score" if low_score else "tag_script_or_length_uncertain" if not agrees else "tag_script_agreement"}


def read_validated_pcm(path: Path, max_seconds: float = 30) -> bytes:
    """Validate the complete payload, including callers that only need format checks."""
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, 16000, "NONE"):
            raise ValueError("Expected local 16 kHz mono PCM16 WAV")
        frames = wav.getnframes()
        duration = frames / 16000
        if not frames or duration > max_seconds:
            raise ValueError("Empty or long segment; split into <=30s segments before inference")
        pcm = wav.readframes(frames)
    if len(pcm) != 2 * frames:
        raise ValueError("Truncated WAV")
    return pcm


def _square_sum(pcm: bytes, vectorized: bool) -> int:
    # wave.readframes returns native byte order. Even 120 s at full scale fits
    # in int64. Widen *before* multiplication, including the -32768 endpoint.
    if vectorized:
        try:
            import numpy as np
        except ImportError:
            pass  # The base workbench runs without inference dependencies.
        else:
            samples = np.frombuffer(pcm, dtype=np.int16)
            return int(np.einsum("i,i->", samples, samples, dtype=np.int64))
    return sum(int(v) ** 2 for v in array.array("h", pcm))


def inspect_wav(path: Path, max_seconds: float = 30, *, vectorized: bool = True) -> dict[str, Any]:
    pcm = read_validated_pcm(path, max_seconds)
    frames = len(pcm) // 2
    rms = math.sqrt(_square_sum(pcm, vectorized) / frames) / 32768
    return {"duration_s": frames / 16000, "rms": rms, "audio_sha256": sha256_file(path)}


class ASRRouter:
    """Shared model workers; optional bounded cross-segment pipeline."""
    def __init__(self, data_root: Path, workers: dict[str, Any], trace_path: Path, debug: bool = False,
                 parallel_requests: bool = False):
        self.root = data_root.resolve()
        self.workers = workers
        self.trace_path = ensure_local_path(self.root, trace_path)
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.debug = debug
        self.lock = threading.Lock()
        self.trace_lock = threading.Lock()
        self.parallel_requests = parallel_requests

    def close(self) -> None:
        for worker in self.workers.values():
            worker.close()

    def transcribe(self, *, audio_path: str, segment_id: str, start_ms: int = 0,
                   end_ms: int | None = None, request_id: str | None = None,
                   language_hint: str | None = None) -> dict[str, Any]:
        if language_hint is not None and (not self.debug or language_hint not in {"en", "zh", "mixed"}):
            raise ValueError("language_hint is available only in explicit debug mode")
        if not isinstance(segment_id, str) or not 0 < len(segment_id) <= 256:
            raise ValueError("Invalid segment_id")
        if request_id is not None and (not isinstance(request_id, str) or not 0 < len(request_id) <= 256):
            raise ValueError("Invalid request_id")
        if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms < 0:
            raise ValueError("start_ms must be nonnegative integer")
        path = ensure_local_path(self.root, audio_path)
        with contextlib.nullcontext() if self.parallel_requests else self.lock:
            started = time.perf_counter()
            info = inspect_wav(path)
            actual_end = start_ms + round(info["duration_s"] * 1000)
            if end_ms is not None and (isinstance(end_ms, bool) or not isinstance(end_ms, int)
                                       or end_ms <= start_ms or abs(end_ms - actual_end) > 100):
                raise ValueError("end_ms disagrees with clip duration")
            result: dict[str, Any] = {"request_id": request_id or uuid4().hex, "segment_id": segment_id,
                "start_ms": start_ms, "end_ms": actual_end if end_ms is None else end_ms,
                "text": "", "raw_text": "", "language_guess": "unknown", "route": "none",
                "model_id": None, "model_revision": None, "decoding_config": None,
                "confidence": None, "fallback_used": False, "fallback_reason": None,
                "candidates": [], "worker_errors": [], "status": "ok", "needs_review": False,
                "language_hint": language_hint, "debug": self.debug, "router_version": ROUTER_VERSION,
                "routing_policy": POLICY, "created_at_utc": utc_now(), **info}
            attempted: set[str] = set()

            def run(route: str) -> dict[str, Any] | None:
                attempted.add(route)
                try:
                    value = {**self.workers[route].predict(path), "route": route}
                    result["candidates"].append(value)
                    return value
                except Exception as exc:
                    # Exception messages from libraries may contain paths/URLs/secrets.
                    result["worker_errors"].append({"route": route, "error_type": type(exc).__name__,
                        "worker_error_type": getattr(exc, "worker_error_type", None)})
                    return None

            selected = None
            if info["rms"] <= POLICY["silence_rms"]:
                result.update(status="silence", fallback_reason="digital_silence_no_model_called")
            else:
                sense = run("sensevoice")
                evidence = language_evidence(sense) if sense else {
                    "language": "unknown", "uncertain": True, "reason": "sensevoice_failed", "confidence": None}
                result["language_evidence"] = evidence
                language = language_hint or evidence["language"]
                result["language_guess"] = language
                uncertain = evidence["uncertain"] and language_hint is None
                if language == "en" and not uncertain:
                    selected = sense
                else:
                    para = run("paraformer_hotword10")
                    selected = para
                    if uncertain:
                        result.update(fallback_used=True, fallback_reason=evidence["reason"], needs_review=True)
                        # No gold text, lexicon matching or length ranking is used to choose.
                        if language == "en" and sense and sense["text"].strip():
                            selected = sense
                    if not para or not para["text"].strip():
                        selected = sense if sense and sense["text"].strip() else para
                        result.update(fallback_used=True, fallback_reason="paraformer_failed_or_empty", needs_review=True)
                if selected is None or not selected["text"].strip():
                    # Empty confident English also gets a second-model attempt.
                    if "paraformer_hotword10" not in attempted:
                        selected = run("paraformer_hotword10")
                    result.update(fallback_used=True, fallback_reason="primary_failed_or_empty", needs_review=True)
                if selected is None or not selected["text"].strip():
                    result["status"] = "failed"
                elif result["worker_errors"]:
                    result.update(fallback_used=True, fallback_reason="worker_failure", needs_review=True)
                if selected:
                    for field in ("text", "raw_text", "route", "model_id", "model_revision", "decoding_config", "confidence"):
                        result[field] = selected.get(field)
            result["latency_s"] = time.perf_counter() - started
            with self.trace_lock, self.trace_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
                handle.flush()
            return result
