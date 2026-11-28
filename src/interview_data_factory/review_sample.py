from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import wave
from array import array
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from .audio import load_audio_manifest, probe_wav
from .common import atomic_write_json, ensure_local_path, read_jsonl, relative_path, sha256_file, utc_now, write_jsonl
from .inventory import load_inventory
from .split import split_path
from .vad import segments_path

REVIEW_SAMPLE_NAME = "review_sample_v1.jsonl"


def review_sample_path(root: Path) -> Path:
    return root / "manifests" / REVIEW_SAMPLE_NAME


def _segment_hash(segment: dict[str, Any]) -> str:
    payload = json.dumps(segment, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def select_video_segments(segments: list[dict[str, Any]], per_video: int, seed: str) -> list[tuple[dict[str, Any], str]]:
    if per_video < 1 or not segments:
        return []
    ordered = sorted(segments, key=lambda item: (item["start_ms"], item["segment_id"]))
    selected: dict[str, tuple[dict[str, Any], str]] = {}

    def add(segment: dict[str, Any], reason: str) -> None:
        selected.setdefault(segment["segment_id"], (segment, reason))

    add(ordered[0], "开头")
    if per_video >= 2:
        add(ordered[len(ordered) // 2], "中间")
    if per_video >= 3:
        add(ordered[-1], "结尾")
    if per_video >= 4:
        add(max(ordered, key=lambda item: item["end_ms"] - item["start_ms"]), "最长")
    if per_video >= 5:
        add(min(ordered, key=lambda item: item["end_ms"] - item["start_ms"]), "最短")
    remaining = [segment for segment in ordered if segment["segment_id"] not in selected]
    random.Random(f"{seed}:{ordered[0]['video_id']}").shuffle(remaining)
    for index, segment in enumerate(remaining[: max(0, per_video - len(selected))], start=6):
        add(segment, f"随机 {index}")
    return sorted(selected.values(), key=lambda item: (item[0]["start_ms"], item[0]["segment_id"]))


def _waveform(path: Path, buckets: int = 160) -> list[float]:
    with wave.open(str(path), "rb") as wav_file:
        frames = wav_file.readframes(wav_file.getnframes())
    samples = array("h")
    samples.frombytes(frames)
    if not samples:
        return [0.0] * buckets
    bucket_size = max(1, (len(samples) + buckets - 1) // buckets)
    peaks: list[float] = []
    for start in range(0, len(samples), bucket_size):
        chunk = samples[start : start + bucket_size]
        peak = max(max(chunk), abs(min(chunk))) if chunk else 0
        peaks.append(round(peak / 32768.0, 4))
    if len(peaks) < buckets:
        peaks.extend([0.0] * (buckets - len(peaks)))
    return peaks[:buckets]


def _extract_clip(ffmpeg: str, audio: Path, destination: Path, start_ms: int, end_ms: int) -> None:
    temporary = destination.with_name(f".{destination.stem}.{uuid4().hex}.tmp.wav")
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-loglevel",
        "error",
        "-n",
        "-ss",
        f"{start_ms / 1000:.3f}",
        "-i",
        str(audio),
        "-t",
        f"{(end_ms - start_ms) / 1000:.3f}",
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(temporary),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "Review clip extraction failed")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def create_review_sample(root: Path, ffmpeg: str, per_video: int = 3, seed: str = "review-v1") -> dict[str, Any]:
    root = root.resolve()
    if per_video < 1 or per_video > 20:
        raise ValueError("per_video must be between 1 and 20")
    destination = review_sample_path(root)
    clip_directory = root / "derived" / "review_clips_v1"
    if destination.exists() or clip_directory.exists():
        raise FileExistsError("Review sample already exists; refusing to overwrite annotations or clips")
    segments = read_jsonl(segments_path(root))
    split = json.loads(split_path(root).read_text(encoding="utf-8"))
    split_by_video = {member["video_id"]: member["split"] for member in split["members"]}
    inventory = {record["video_id"]: record for record in load_inventory(root)}
    audio_by_video = {receipt["video_id"]: receipt for receipt in load_audio_manifest(root)}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for segment in segments:
        grouped[segment["video_id"]].append(segment)

    sample: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for video_id in sorted(grouped):
        for segment, reason in select_video_segments(grouped[video_id], per_video, seed):
            try:
                audio = ensure_local_path(root, segment["audio_path"])
                clip = clip_directory / f"{segment['segment_id']}.wav"
                _extract_clip(ffmpeg, audio, clip, segment["start_ms"], segment["end_ms"])
                clip_info = probe_wav(clip)
                expected_duration = (segment["end_ms"] - segment["start_ms"]) / 1000
                if abs(clip_info["duration_s"] - expected_duration) > 0.05:
                    raise ValueError(f"Clip duration mismatch for {segment['segment_id']}")
                sample.append(
                    {
                        **segment,
                        "source_segment_hash": _segment_hash(segment),
                        "sample_reason": reason,
                        "split": split_by_video.get(video_id, "unassigned"),
                        "source_path": inventory[video_id]["source_path"],
                        "source_wav_duration_s": audio_by_video[video_id]["duration_s"],
                        "clip_path": relative_path(root, clip),
                        "clip_sha256": sha256_file(clip),
                        "clip_duration_s": clip_info["duration_s"],
                        "waveform": _waveform(clip),
                    }
                )
            except Exception as exc:
                errors.append({"segment_id": segment["segment_id"], "error": str(exc)})
    write_jsonl(destination, sample)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "seed": seed,
        "per_video": per_video,
        "video_count": len(grouped),
        "sample_count": len(sample),
        "split_counts": dict(Counter(item["split"] for item in sample)),
        "reason_counts": dict(Counter(item["sample_reason"] for item in sample)),
        "error_count": len(errors),
        "errors": errors,
    }
    atomic_write_json(root / "manifests" / "review_sample_summary_v1.json", summary)
    return summary


def load_review_sample(root: Path) -> list[dict[str, Any]]:
    path = review_sample_path(root)
    if not path.is_file():
        raise FileNotFoundError(f"Review sample does not exist: {path}; run review-sample first")
    return read_jsonl(path)
