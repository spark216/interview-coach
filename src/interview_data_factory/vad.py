from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any, Protocol

from .audio import load_audio_manifest
from .common import atomic_write_json, ensure_local_path, utc_now, write_jsonl

_SILENCE_START = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")
SEGMENTS_NAME = "segments_draft_v1.jsonl"


class VadAdapter(Protocol):
    def detect(self, audio_path: Path) -> list[tuple[float, float]]:
        ...


def segments_path(root: Path) -> Path:
    return root / "manifests" / SEGMENTS_NAME


def _silence_intervals(ffmpeg: str, audio: Path, noise_db: float, min_silence_s: float) -> list[tuple[float, float]]:
    command = [
        ffmpeg,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-loglevel",
        "info",
        "-i",
        str(audio),
        "-map",
        "0:a:0",
        "-vn",
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_silence_s}",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "FFmpeg silence detection failed")
    intervals: list[tuple[float, float]] = []
    start: float | None = None
    for line in result.stderr.splitlines():
        start_match = _SILENCE_START.search(line)
        if start_match:
            start = float(start_match.group(1))
            continue
        end_match = _SILENCE_END.search(line)
        if end_match and start is not None:
            intervals.append((start, float(end_match.group(1))))
            start = None
    return intervals


def _speech_intervals(
    duration_s: float,
    silences: list[tuple[float, float]],
    min_speech_s: float,
) -> list[tuple[float, float]]:
    speech: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in sorted(silences):
        start = max(0.0, min(start, duration_s))
        end = max(start, min(end, duration_s))
        if start - cursor >= min_speech_s:
            speech.append((cursor, start))
        cursor = max(cursor, end)
    if duration_s - cursor >= min_speech_s:
        speech.append((cursor, duration_s))
    return speech


def _cap_duration(intervals: list[tuple[float, float]], max_segment_s: float) -> list[tuple[float, float]]:
    capped: list[tuple[float, float]] = []
    for start, end in intervals:
        duration = end - start
        pieces = max(1, math.ceil(duration / max_segment_s))
        piece_duration = duration / pieces
        for index in range(pieces):
            piece_start = start + index * piece_duration
            piece_end = end if index == pieces - 1 else start + (index + 1) * piece_duration
            capped.append((piece_start, piece_end))
    return capped


def run_vad(
    root: Path,
    ffmpeg: str,
    noise_db: float = -35.0,
    min_silence_s: float = 0.5,
    min_speech_s: float = 0.5,
    max_segment_s: float = 20.0,
) -> dict[str, Any]:
    root = root.resolve()
    destination = segments_path(root)
    segment_directory = root / "derived" / "segments_v1"
    if destination.exists() or segment_directory.exists():
        raise FileExistsError("Draft VAD output already exists; refusing to overwrite possible reviewed annotations")
    receipts = load_audio_manifest(root)
    all_segments: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for receipt in receipts:
        try:
            audio = ensure_local_path(root, receipt["audio_path"])
            duration_s = float(receipt["duration_s"])
            silences = _silence_intervals(ffmpeg, audio, noise_db, min_silence_s)
            speech = _speech_intervals(duration_s, silences, min_speech_s)
            capped = _cap_duration(speech, max_segment_s)
            video_segments: list[dict[str, Any]] = []
            for index, (start, end) in enumerate(capped, start=1):
                video_segments.append(
                    {
                        "schema_version": 1,
                        "segment_id": f"{receipt['video_id']}_{index:06d}",
                        "video_id": receipt["video_id"],
                        "audio_path": receipt["audio_path"],
                        "source_audio_sha256": receipt["audio_sha256"],
                        "timeline": "extracted_wav",
                        "source_audio_start_time_s": receipt.get("source_audio_start_time_s"),
                        "start_ms": round(start * 1000),
                        "end_ms": round(end * 1000),
                        "speaker_role": "unknown",
                        "language_type": "unknown",
                        "overlap": None,
                        "label_quality": "unlabeled",
                        "segmentation_method": "ffmpeg_silence_complement_equal_split",
                        "needs_review": True,
                    }
                )
            write_jsonl(segment_directory / f"{receipt['video_id']}.jsonl", video_segments)
            all_segments.extend(video_segments)
        except Exception as exc:
            errors.append({"video_id": receipt["video_id"], "error": str(exc)})
    write_jsonl(destination, all_segments)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "video_count": len(receipts),
        "completed_video_count": len(receipts) - len(errors),
        "segment_count": len(all_segments),
        "speech_duration_s": sum((segment["end_ms"] - segment["start_ms"]) / 1000 for segment in all_segments),
        "noise_db": noise_db,
        "min_silence_s": min_silence_s,
        "min_speech_s": min_speech_s,
        "max_segment_s": max_segment_s,
        "needs_manual_review": True,
        "error_count": len(errors),
        "errors": errors,
    }
    atomic_write_json(root / "manifests" / "segments_summary_v1.json", summary)
    return summary
