from __future__ import annotations

import json
import os
import shutil
import subprocess
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from uuid import uuid4

from .common import (
    atomic_write_json,
    ensure_local_path,
    read_jsonl,
    relative_path,
    sha256_file,
    utc_now,
    write_jsonl,
)
from .inventory import load_inventory

AUDIO_MANIFEST_NAME = "audio_manifest_v1.jsonl"


def audio_manifest_path(root: Path) -> Path:
    return root / "manifests" / AUDIO_MANIFEST_NAME


def probe_wav(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as wav_file:
        sample_rate = wav_file.getframerate()
        frames = wav_file.getnframes()
        return {
            "sample_rate": sample_rate,
            "channels": wav_file.getnchannels(),
            "sample_width": wav_file.getsampwidth(),
            "frame_count": frames,
            "duration_s": frames / sample_rate,
        }


def _output_paths(root: Path, video_id: str) -> tuple[Path, Path, Path]:
    return (
        root / "derived" / "audio_16k" / f"{video_id}.wav",
        root / "derived" / "original_audio" / f"{video_id}.mka",
        root / "derived" / "receipts" / f"{video_id}.json",
    )


def _run_ffmpeg(ffmpeg: str, arguments: list[str], timeout_s: int = 1800) -> None:
    command = [
        ffmpeg,
        "-nostdin",
        "-protocol_whitelist",
        "file,pipe",
        "-hide_banner",
        "-loglevel",
        "error",
        "-n",
        *arguments,
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffmpeg failed without an error message")


def _timeline_metadata(record: dict[str, Any], wav: Path) -> dict[str, Any]:
    info = probe_wav(wav)
    if (info["sample_rate"], info["channels"], info["sample_width"]) != (16000, 1, 2):
        raise ValueError(f"Unexpected WAV format: {wav}")
    audio_stream = record["audio_streams"][0]
    return {
        "duration_s": info["duration_s"],
        "frame_count": info["frame_count"],
        "source_container_duration_s": record.get("duration_s"),
        "source_audio_duration_s": audio_stream.get("duration_s"),
        "source_audio_start_time_s": audio_stream.get("start_time_s"),
        "timeline": "extracted_wav",
    }


def _load_valid_receipt(
    root: Path,
    record: dict[str, Any],
    wav: Path,
    original: Path,
    receipt_path: Path,
) -> dict[str, Any] | None:
    if not (wav.is_file() and original.is_file() and receipt_path.is_file()):
        return None
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if (
        receipt.get("source_sha256") != record["source_sha256"]
        or receipt.get("audio_path") != relative_path(root, wav)
        or receipt.get("original_audio_path") != relative_path(root, original)
    ):
        return None
    try:
        updated = {**receipt, **_timeline_metadata(record, wav), "schema_version": 2}
    except (ValueError, wave.Error, OSError):
        return None
    if updated != receipt:
        atomic_write_json(receipt_path, updated)
    return updated


def _move_orphans(root: Path, video_id: str, paths: list[Path]) -> None:
    existing = [path for path in paths if path.exists()]
    if not existing:
        return
    destination = root / "derived" / "orphans" / f"{video_id}-{uuid4().hex[:8]}"
    destination.mkdir(parents=True, exist_ok=False)
    for path in existing:
        shutil.move(str(path), str(destination / path.name))


def _extract_one(root: Path, ffmpeg: str, record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    video_id = record["video_id"]
    source = ensure_local_path(root, record["source_path"])
    wav, original, receipt_path = _output_paths(root, video_id)
    existing = _load_valid_receipt(root, record, wav, original, receipt_path)
    if existing is not None:
        return existing, True
    _move_orphans(root, video_id, [wav, original, receipt_path])

    wav.parent.mkdir(parents=True, exist_ok=True)
    original.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex
    wav_temp = wav.with_name(f".{video_id}.{token}.tmp.wav")
    original_temp = original.with_name(f".{video_id}.{token}.tmp.mka")
    try:
        _run_ffmpeg(
            ffmpeg,
            [
                "-i",
                str(source),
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
                str(wav_temp),
            ],
        )
        _run_ffmpeg(
            ffmpeg,
            ["-i", str(source), "-map", "0:a:0", "-vn", "-c:a", "copy", "-f", "matroska", str(original_temp)],
        )
        receipt = {
            "schema_version": 2,
            "video_id": video_id,
            "source_path": record["source_path"],
            "source_sha256": record["source_sha256"],
            "audio_path": relative_path(root, wav),
            "original_audio_path": relative_path(root, original),
            "audio_sha256": sha256_file(wav_temp),
            "original_container_sha256": sha256_file(original_temp),
            "sample_rate": 16000,
            "channels": 1,
            "sample_format": "pcm_s16le",
            **_timeline_metadata(record, wav_temp),
            "status": "ok",
            "created_at_utc": utc_now(),
        }
        os.replace(wav_temp, wav)
        os.replace(original_temp, original)
        atomic_write_json(receipt_path, receipt)
        return receipt, False
    finally:
        wav_temp.unlink(missing_ok=True)
        original_temp.unlink(missing_ok=True)


def run_extract(root: Path, ffmpeg: str, workers: int = 2) -> dict[str, Any]:
    root = root.resolve()
    records = [record for record in load_inventory(root) if record.get("status") == "ok"]
    receipts: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    skipped = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(_extract_one, root, ffmpeg, record): record for record in records}
        for future in as_completed(futures):
            record = futures[future]
            try:
                receipt, was_skipped = future.result()
                receipts.append(receipt)
                skipped += int(was_skipped)
            except Exception as exc:
                errors.append({"video_id": record["video_id"], "error": str(exc)})
    receipts.sort(key=lambda item: item["video_id"])
    write_jsonl(audio_manifest_path(root), receipts)
    summary = {
        "schema_version": 2,
        "created_at_utc": utc_now(),
        "requested_video_count": len(records),
        "completed_video_count": len(receipts),
        "newly_extracted_count": len(receipts) - skipped,
        "resumed_skip_count": skipped,
        "error_count": len(errors),
        "errors": errors,
    }
    atomic_write_json(root / "manifests" / "audio_summary_v1.json", summary)
    return summary


def load_audio_manifest(root: Path) -> list[dict[str, Any]]:
    path = audio_manifest_path(root)
    if not path.is_file():
        raise FileNotFoundError(f"Audio manifest does not exist: {path}")
    return read_jsonl(path)
