from __future__ import annotations

import json
import wave
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .audio import audio_manifest_path
from .common import atomic_write_json, ensure_local_path, read_jsonl, utc_now
from .inventory import inventory_paths, load_inventory
from .media import recording_family_for_path
from .split import split_path
from .vad import segments_path


def _read_json_if_exists(path: Path) -> Any:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def validate_data(root: Path) -> dict[str, Any]:
    root = root.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    records = load_inventory(root)
    ids = [record["video_id"] for record in records]
    hashes = [record["source_sha256"] for record in records]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate video_id values in inventory")
    if len(hashes) != len(set(hashes)):
        errors.append("Duplicate content hashes in inventory")
    valid_ids = set()
    for record in records:
        source = ensure_local_path(root, record["source_path"])
        if not source.is_file():
            errors.append(f"Missing source: {record['source_path']}")
        if record.get("status") == "ok":
            valid_ids.add(record["video_id"])
        for duplicate in record.get("duplicate_paths", []):
            if not ensure_local_path(root, duplicate).is_file():
                warnings.append(f"Missing duplicate source: {duplicate}")

    split = _read_json_if_exists(split_path(root)) or _read_json_if_exists(split_path(root, frozen=True))
    if split:
        member_ids = [member["video_id"] for member in split["members"]]
        if len(member_ids) != len(set(member_ids)):
            errors.append("A video occurs more than once in split")
        if set(member_ids) != valid_ids:
            errors.append("Split does not cover exactly the readable unique inventory")
        unknown_splits = {member["split"] for member in split["members"]} - {"train", "dev", "test"}
        if unknown_splits:
            errors.append(f"Unknown split labels: {sorted(unknown_splits)}")
        family_splits: dict[str, set[str]] = defaultdict(set)
        for member in split["members"]:
            family = member.get("recording_family") or recording_family_for_path(member["source_path"])
            family_splits[family].add(member["split"])
        leaking_families = sorted(family for family, labels in family_splits.items() if len(labels) > 1)
        if leaking_families:
            errors.append(f"Recording families cross split boundaries: {leaking_families}")

    audio_path = audio_manifest_path(root)
    if audio_path.is_file():
        for receipt in read_jsonl(audio_path):
            for field in ("audio_path", "original_audio_path"):
                if not ensure_local_path(root, receipt[field]).is_file():
                    errors.append(f"Missing {field}: {receipt[field]}")
            wav_path = ensure_local_path(root, receipt["audio_path"])
            if wav_path.is_file():
                try:
                    with wave.open(str(wav_path), "rb") as wav_file:
                        sample_rate = wav_file.getframerate()
                        channels = wav_file.getnchannels()
                        sample_width = wav_file.getsampwidth()
                        wav_duration = wav_file.getnframes() / sample_rate
                    if (sample_rate, channels, sample_width) != (16000, 1, 2):
                        errors.append(f"Unexpected WAV format: {receipt['audio_path']}")
                    source_duration = receipt.get("source_audio_duration_s")
                    if source_duration is not None and abs(wav_duration - source_duration) > 0.25:
                        errors.append(f"WAV/source-audio duration mismatch: {receipt['audio_path']}")
                    if abs(wav_duration - receipt["duration_s"]) > 0.01:
                        errors.append(f"WAV/receipt duration mismatch: {receipt['audio_path']}")
                except (wave.Error, OSError, ZeroDivisionError) as exc:
                    errors.append(f"Invalid WAV {receipt['audio_path']}: {exc}")
            if receipt["video_id"] not in valid_ids:
                errors.append(f"Audio receipt has unknown video_id: {receipt['video_id']}")

    segment_file = segments_path(root)
    segment_count = 0
    if segment_file.is_file():
        segments = read_jsonl(segment_file)
        segment_count = len(segments)
        segment_ids = [segment["segment_id"] for segment in segments]
        if len(segment_ids) != len(set(segment_ids)):
            errors.append("Duplicate segment_id values")
        durations = {
            receipt["video_id"]: receipt.get("duration_s")
            for receipt in read_jsonl(audio_path)
        } if audio_path.is_file() else {}
        previous_end: dict[str, int] = defaultdict(int)
        for segment in segments:
            start = segment["start_ms"]
            end = segment["end_ms"]
            video_id = segment["video_id"]
            if start < previous_end[video_id] or end <= start:
                errors.append(f"Invalid or overlapping segment timing: {segment['segment_id']}")
            previous_end[video_id] = end
            duration_s = durations.get(video_id)
            if duration_s is not None and end > round(duration_s * 1000) + 100:
                errors.append(f"Segment exceeds source duration: {segment['segment_id']}")
            if not ensure_local_path(root, segment["audio_path"]).is_file():
                errors.append(f"Missing segment audio: {segment['audio_path']}")
    result = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "unique_video_count": len(records),
        "segment_count": segment_count,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }
    atomic_write_json(root / "derived" / "reports" / "validation_v1.json", result)
    return result


def generate_report(root: Path) -> Path:
    root = root.resolve()
    records = load_inventory(root)
    _, summary_path = inventory_paths(root)
    summary = _read_json_if_exists(summary_path) or {}
    split = _read_json_if_exists(split_path(root)) or _read_json_if_exists(split_path(root, frozen=True))
    audio_summary = _read_json_if_exists(root / "manifests" / "audio_summary_v1.json")
    segment_summary = _read_json_if_exists(root / "manifests" / "segments_summary_v1.json")
    lines = [
        "# 本地数据工厂报告",
        "",
        "> 本报告及输入数据均只保存在本地，不包含任何上传操作。",
        "",
        "## 总览",
        "",
        f"- 源文件数：{summary.get('source_file_count', len(records))}",
        f"- 唯一内容视频数：{summary.get('unique_video_count', len(records))}",
        f"- 重复文件数：{summary.get('duplicate_file_count', 0)}",
        f"- 唯一视频总时长：{summary.get('total_unique_duration_s', 0) / 3600:.3f} 小时",
        f"- 盘点错误数：{summary.get('error_count', 0)}",
        "",
    ]
    if split:
        lines.extend(["## Split", "", f"- 状态：{split['status']}", f"- 数量：{split['counts']}", ""])
    if audio_summary:
        lines.extend(
            [
                "## 音轨抽取",
                "",
                f"- 完成：{audio_summary['completed_video_count']}/{audio_summary['requested_video_count']}",
                f"- 断点跳过：{audio_summary['resumed_skip_count']}",
                f"- 错误：{audio_summary['error_count']}",
                "",
            ]
        )
    if segment_summary:
        lines.extend(
            [
                "## VAD 草案",
                "",
                f"- 片段数：{segment_summary['segment_count']}",
                f"- 检测语音时长：{segment_summary['speech_duration_s'] / 3600:.3f} 小时",
                "- 所有片段均保留 `needs_review=true`，不能直接视为金标。",
                "",
            ]
        )
    lines.extend(
        [
            "## 视频技术清单",
            "",
            "| video_id | 分钟 | 分辨率 | 音频编码 | 采样率 | 声道 | 音频码率 | 重复文件数 |",
            "|---|---:|---|---|---:|---:|---:|---:|",
        ]
    )
    for record in records:
        video = record.get("video_streams", [{}])[0] if record.get("video_streams") else {}
        audio = record.get("audio_streams", [{}])[0] if record.get("audio_streams") else {}
        resolution = f"{video.get('width', '?')}x{video.get('height', '?')}"
        lines.append(
            f"| {record['video_id']} | {(record.get('duration_s') or 0) / 60:.2f} | {resolution} | "
            f"{audio.get('codec', '?')} | {audio.get('sample_rate', '?')} | {audio.get('channels', '?')} | "
            f"{audio.get('bit_rate', '?')} | {len(record.get('duplicate_paths', []))} |"
        )
    duplicate_records = [record for record in records if record.get("duplicate_paths")]
    if duplicate_records:
        lines.extend(["", "## 内容完全相同的文件组", ""])
        for record in duplicate_records:
            lines.append(f"- `{record['source_path']}` = " + " = ".join(f"`{path}`" for path in record["duplicate_paths"]))
    destination = root / "derived" / "reports" / "data_factory_report.md"
    from .common import atomic_write_text

    atomic_write_text(destination, "\n".join(lines) + "\n")
    return destination
