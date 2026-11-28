from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .audio import load_audio_manifest
from .common import atomic_write_json, atomic_write_text, read_jsonl, utc_now


def generate_srt_report(root: Path) -> dict[str, Any]:
    root = root.resolve()
    summary = json.loads((root / "manifests" / "srt_import_summary_v1.json").read_text(encoding="utf-8"))
    quality = read_jsonl(root / "manifests" / "srt_video_quality_v1.jsonl")
    candidates = read_jsonl(root / "manifests" / "srt_segments_draft_v1.jsonl")
    suggestions = read_jsonl(root / "manifests" / "review_suggestions_v1.jsonl")
    audio = {receipt["video_id"]: receipt for receipt in load_audio_manifest(root)}
    errors: list[str] = []
    segment_ids = [candidate["segment_id"] for candidate in candidates]
    if len(segment_ids) != len(set(segment_ids)):
        errors.append("Duplicate SRT segment IDs")
    for candidate in candidates:
        if not candidate["text"].strip():
            errors.append(f"Empty transcript: {candidate['segment_id']}")
        if candidate["start_ms"] < 0 or candidate["end_ms"] <= candidate["start_ms"]:
            errors.append(f"Invalid boundaries: {candidate['segment_id']}")
        duration_s = audio[candidate["video_id"]]["duration_s"]
        if candidate["end_ms"] > round(duration_s * 1000) + 100:
            errors.append(f"Candidate exceeds WAV duration: {candidate['segment_id']}")
        if candidate["training_candidate"] and candidate["quality_flags"]:
            errors.append(f"Flagged candidate marked trainable: {candidate['segment_id']}")
    suggestion_counts = Counter(item["suggestion_status"] for item in suggestions)
    validation = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "candidate_count": len(candidates),
        "review_suggestion_count": len(suggestions),
        "error_count": len(errors),
        "errors": errors,
        "suggestion_status_counts": dict(suggestion_counts),
    }
    atomic_write_json(root / "derived" / "reports" / "srt_validation_v1.json", validation)

    lines = [
        "# SRT 文稿导入与质量报告",
        "",
        "> 所有文本均为 `silver_srt_unverified`，不能未经复核直接视为人工金标。",
        "",
        "## 总览",
        "",
        f"- SRT 文件：{summary['subtitle_file_count']} 份",
        f"- 匹配视频：{summary['matched_video_count']} 个；缺失：{summary['missing_video_count']} 个",
        f"- 银标片段：{summary['segment_count']} 条",
        f"- 基础筛选后候选：{summary['training_candidate_count']} 条",
        f"- 开头语言待复核视频：{summary['early_language_review_video_count']} 个",
        f"- 时间轴较不明确视频：{summary['ambiguous_timeline_video_count']} 个",
        f"- 72 条抽检建议：ready {suggestion_counts.get('ready', 0)}，partial {suggestion_counts.get('partial', 0)}，missing {suggestion_counts.get('missing', 0)}",
        f"- 结构校验错误：{len(errors)}",
        "",
        "## 优先复核",
        "",
    ]
    priority = [record for record in quality if record.get("early_language_review") or record.get("offset_ambiguous") or record.get("mapping_method") == "recording_family_inferred"]
    if not priority:
        lines.append("- 无")
    for record in priority:
        reasons = []
        if record.get("early_language_review"):
            reasons.append("开头语言")
        if record.get("offset_ambiguous"):
            reasons.append("时间轴不唯一")
        if record.get("mapping_method") == "recording_family_inferred":
            reasons.append("同录制家族推断")
        lines.append(
            f"- `{record['video_id']}`：{'、'.join(reasons)}；offset={record.get('offset_ms')}ms，"
            f"语音覆盖={record.get('speech_coverage', 0):.3f}，零偏移覆盖={record.get('zero_offset_coverage', 0):.3f}"
        )
    lines.extend(
        [
            "",
            "## 每视频指标",
            "",
            "| video_id | split | 匹配方式 | 字幕条数 | 基础候选 | 偏移 ms | 语音覆盖 | 开头语言复核 | 时间轴不明确 |",
            "|---|---|---|---:|---:|---:|---:|---|---|",
        ]
    )
    for record in quality:
        if "video_id" not in record:
            continue
        lines.append(
            f"| {record['video_id']} | {record['split']} | {record['mapping_method']} | {record['cue_count']} | "
            f"{record['training_candidate_count']} | {record['offset_ms']} | {record['speech_coverage']:.3f} | "
            f"{record['early_language_review']} | {record['offset_ambiguous']} |"
        )
    lines.extend(
        [
            "",
            "## 使用顺序",
            "",
            "1. 先复核开头语言、时间轴不明确和同录制家族推断的视频。",
            "2. 在校对台使用软件建议文本，不要直接批量接受。",
            "3. 确认 dev/test 金标后，再决定银标训练规模。",
            "4. 片段文件目前仍引用完整 WAV 和时间边界，尚未批量生成训练切片。",
        ]
    )
    destination = root / "derived" / "reports" / "srt_import_report.md"
    atomic_write_text(destination, "\n".join(lines) + "\n")
    return {"report_path": str(destination), **validation}
