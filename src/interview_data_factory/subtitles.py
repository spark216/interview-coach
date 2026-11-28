from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .audio import load_audio_manifest
from .common import atomic_write_json, read_jsonl, relative_path, sha256_file, utc_now, write_jsonl
from .inventory import load_inventory
from .media import recording_family_for_path
from .review_sample import load_review_sample
from .split import split_path
from .vad import segments_path

_TIMESTAMP = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})"
)
_TAG = re.compile(r"<[^>]+>")
_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_LATIN = re.compile(r"[A-Za-z]")


def parse_timestamp(value: str) -> int:
    hours, minutes, rest = value.replace(",", ".").split(":")
    seconds, milliseconds = rest.split(".")
    return ((int(hours) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(milliseconds)


def _decode_srt(path: Path) -> str:
    payload = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Cannot decode subtitle file: {path}")


def parse_srt(path: Path) -> list[dict[str, Any]]:
    content = _decode_srt(path).replace("\r\n", "\n").replace("\r", "\n").strip()
    cues: list[dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", content):
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        timestamp_index = next((index for index, line in enumerate(lines) if "-->" in line), None)
        if timestamp_index is None:
            continue
        match = _TIMESTAMP.search(lines[timestamp_index])
        if not match:
            raise ValueError(f"Invalid SRT timestamp in {path}: {lines[timestamp_index]}")
        start_ms = parse_timestamp(match.group("start"))
        end_ms = parse_timestamp(match.group("end"))
        if end_ms <= start_ms:
            raise ValueError(f"Invalid SRT duration in {path}: {lines[timestamp_index]}")
        text = " ".join(_TAG.sub("", line) for line in lines[timestamp_index + 1 :]).strip()
        cues.append({"cue_index": len(cues) + 1, "start_ms": start_ms, "end_ms": end_ms, "text": text})
    if not cues:
        raise ValueError(f"No subtitle cues found in {path}")
    return sorted(cues, key=lambda cue: (cue["start_ms"], cue["end_ms"]))


def guess_language(text: str) -> str:
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    total = cjk + latin
    if not total:
        return "unknown"
    if cjk / total >= 0.8:
        return "zh"
    if latin / total >= 0.8:
        return "en"
    return "mixed"


def _srt_stem(path: Path) -> str:
    name = path.name
    return name[: -len("_文稿.srt")] if name.endswith("_文稿.srt") else path.stem


def match_subtitle_files(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records = load_inventory(root)
    by_stem: dict[str, dict[str, Any]] = {}
    for record in records:
        for source in [record["source_path"], *record.get("duplicate_paths", [])]:
            by_stem[Path(source).stem] = record
    matches: list[dict[str, Any]] = []
    matched_video_ids: set[str] = set()
    subtitle_files = sorted((root / "文稿").glob("*.srt"), key=lambda path: path.name)
    for path in subtitle_files:
        record = by_stem.get(_srt_stem(path))
        if record is None:
            matches.append({"srt_path": relative_path(root, path), "status": "unmatched_file"})
            continue
        matches.append(
            {
                "srt_path": relative_path(root, path),
                "video_id": record["video_id"],
                "subtitle_video_id": record["video_id"],
                "mapping_method": "exact_stem",
                "status": "matched",
            }
        )
        matched_video_ids.add(record["video_id"])

    by_family: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for match in matches:
        if match["status"] == "matched":
            record = next(item for item in records if item["video_id"] == match["video_id"])
            by_family[record["recording_family"]].append(match)
    for record in records:
        if record["video_id"] in matched_video_ids or record["recording_family"] not in by_family:
            continue
        candidates = by_family[record["recording_family"]]
        if len(candidates) != 1:
            continue
        source = candidates[0]
        source_record = next(item for item in records if item["video_id"] == source["video_id"])
        duration_difference = abs((record.get("duration_s") or 0) - (source_record.get("duration_s") or 0))
        if duration_difference <= 0.25:
            matches.append(
                {
                    "srt_path": source["srt_path"],
                    "video_id": record["video_id"],
                    "subtitle_video_id": source["video_id"],
                    "mapping_method": "recording_family_inferred",
                    "duration_difference_s": duration_difference,
                    "status": "matched",
                }
            )
            matched_video_ids.add(record["video_id"])
    matched_ids = {match.get("video_id") for match in matches if match["status"] == "matched"}
    unmatched_videos = [
        {"video_id": record["video_id"], "source_path": record["source_path"], "status": "missing_subtitle"}
        for record in records
        if record["video_id"] not in matched_ids
    ]
    return matches, unmatched_videos


def _intersection(start: int, end: int, intervals: list[tuple[int, int]]) -> int:
    return sum(max(0, min(end, right) - max(start, left)) for left, right in intervals if left < end and right > start)


def _coverage(cues: list[dict[str, Any]], intervals: list[tuple[int, int]], offset_ms: int, duration_ms: int) -> float:
    covered = 0
    total = 0
    for cue in cues:
        start = max(0, cue["start_ms"] - offset_ms)
        end = min(duration_ms, cue["end_ms"] - offset_ms)
        if end <= start:
            continue
        total += end - start
        covered += _intersection(start, end, intervals)
    return covered / max(1, total)


def calibrate_timeline(
    cues: list[dict[str, Any]],
    vad_segments: list[dict[str, Any]],
    duration_ms: int,
    expected_offset_ms: int,
) -> dict[str, Any]:
    merged: list[tuple[int, int]] = []
    for segment in sorted(vad_segments, key=lambda item: item["start_ms"]):
        start, end = segment["start_ms"], segment["end_ms"]
        if merged and start <= merged[-1][1] + 100:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    candidates = set(range(-1000, 2001, 50)) | {0, expected_offset_ms}
    scores = {
        offset: round(_coverage(cues, merged, offset, duration_ms), 8)
        for offset in candidates
    }
    best_offset = max(scores, key=lambda offset: (scores[offset], -abs(offset - expected_offset_ms)))
    best_score = scores[best_offset]
    near_best = [offset for offset, score in scores.items() if score >= best_score - 0.002]
    return {
        "offset_ms": best_offset,
        "speech_coverage": best_score,
        "zero_offset_coverage": scores[0],
        "expected_offset_ms": expected_offset_ms,
        "expected_offset_coverage": scores[expected_offset_ms],
        "offset_ambiguous": max(near_best) - min(near_best) > 200,
        "calibration_method": "srt_intervals_vs_ffmpeg_vad",
    }


def _join_text(parts: list[str]) -> str:
    result = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if result and result[-1].isascii() and result[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            result += " "
        result += part
    return result


def _load_vad_segments(root: Path, video_id: str) -> list[dict[str, Any]]:
    path = root / "derived" / "segments_v1" / f"{video_id}.jsonl"
    return read_jsonl(path) if path.is_file() else []


def import_subtitles(root: Path) -> dict[str, Any]:
    root = root.resolve()
    destination = root / "manifests" / "srt_segments_draft_v1.jsonl"
    quality_destination = root / "manifests" / "srt_video_quality_v1.jsonl"
    summary_destination = root / "manifests" / "srt_import_summary_v1.json"
    if any(path.exists() for path in (destination, quality_destination, summary_destination)):
        raise FileExistsError("SRT import outputs already exist; refusing to overwrite reviewed data")
    matches, unmatched_videos = match_subtitle_files(root)
    inventory = {record["video_id"]: record for record in load_inventory(root)}
    audio = {receipt["video_id"]: receipt for receipt in load_audio_manifest(root)}
    split = json.loads(split_path(root).read_text(encoding="utf-8"))
    split_by_video = {member["video_id"]: member["split"] for member in split["members"]}
    hash_groups: dict[str, list[str]] = defaultdict(list)
    for match in matches:
        if match["status"] == "matched":
            hash_groups[sha256_file(root / match["srt_path"])].append(match["video_id"])
    duplicate_by_video = {
        video_id: [other for other in group if other != video_id]
        for group in hash_groups.values() if len(group) > 1
        for video_id in group
    }

    all_candidates: list[dict[str, Any]] = []
    quality_records: list[dict[str, Any]] = []
    transformed_by_video: dict[str, list[dict[str, Any]]] = {}
    for match in matches:
        if match["status"] != "matched":
            quality_records.append(match)
            continue
        video_id = match["video_id"]
        cues = parse_srt(root / match["srt_path"])
        receipt = audio[video_id]
        duration_ms = round(receipt["duration_s"] * 1000)
        expected_offset = round((receipt.get("source_audio_start_time_s") or 0) * 1000)
        calibration = calibrate_timeline(cues, _load_vad_segments(root, video_id), duration_ms, expected_offset)
        offset = calibration["offset_ms"]
        early_text = _join_text([cue["text"] for cue in cues if cue["start_ms"] < 120000])
        early_language_review = guess_language(early_text) == "zh"
        transformed: list[dict[str, Any]] = []
        previous_end = -1
        overlap_count = 0
        for cue in cues:
            start = max(0, cue["start_ms"] - offset)
            end = min(duration_ms, cue["end_ms"] - offset)
            if cue["start_ms"] < previous_end:
                overlap_count += 1
            previous_end = max(previous_end, cue["end_ms"])
            if end <= start or not cue["text"]:
                continue
            flags: list[str] = []
            duration = end - start
            if duration < 300:
                flags.append("too_short")
            if duration > 20000:
                flags.append("too_long")
            if early_language_review and cue["start_ms"] < 120000:
                flags.append("early_language_review")
            candidate = {
                "schema_version": 1,
                "segment_id": f"{video_id}_srt_{cue['cue_index']:06d}",
                "video_id": video_id,
                "split": split_by_video.get(video_id, "unassigned"),
                "audio_path": receipt["audio_path"],
                "source_audio_sha256": receipt["audio_sha256"],
                "timeline": "extracted_wav",
                "start_ms": start,
                "end_ms": end,
                "text": cue["text"],
                "transcript": cue["text"],
                "label_quality": "silver_srt_unverified",
                "needs_review": True,
                "speaker_role": "unknown",
                "language_type": "unknown",
                "language_guess": guess_language(cue["text"]),
                "srt_cue_index": cue["cue_index"],
                "srt_path": match["srt_path"],
                "mapping_method": match["mapping_method"],
                "timeline_offset_ms": offset,
                "quality_flags": flags,
                "training_candidate": not flags,
            }
            transformed.append(candidate)
            all_candidates.append(candidate)
        transformed_by_video[video_id] = transformed
        quality_records.append(
            {
                "video_id": video_id,
                "split": split_by_video.get(video_id, "unassigned"),
                "srt_path": match["srt_path"],
                "mapping_method": match["mapping_method"],
                "subtitle_video_id": match["subtitle_video_id"],
                "cue_count": len(cues),
                "candidate_count": len(transformed),
                "training_candidate_count": sum(item["training_candidate"] for item in transformed),
                "early_language_review": early_language_review,
                "early_language_guess": guess_language(early_text),
                "overlap_cue_count": overlap_count,
                "duplicate_subtitle_video_ids": duplicate_by_video.get(video_id, []),
                **calibration,
            }
        )
    write_jsonl(destination, all_candidates)
    write_jsonl(quality_destination, quality_records)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "subtitle_file_count": len(list((root / "文稿").glob("*.srt"))),
        "matched_video_count": sum(record.get("video_id") is not None for record in quality_records),
        "missing_video_count": len(unmatched_videos),
        "missing_videos": unmatched_videos,
        "segment_count": len(all_candidates),
        "training_candidate_count": sum(item["training_candidate"] for item in all_candidates),
        "early_language_review_video_count": sum(record.get("early_language_review", False) for record in quality_records),
        "ambiguous_timeline_video_count": sum(record.get("offset_ambiguous", False) for record in quality_records),
        "label_quality": "silver_srt_unverified",
        "ready_for_training_without_review": False,
    }
    atomic_write_json(summary_destination, summary)
    build_review_suggestions(root, transformed_by_video)
    from .srt_report import generate_srt_report

    generate_srt_report(root)
    return summary


def build_review_suggestions(root: Path, transformed_by_video: dict[str, list[dict[str, Any]]]) -> None:
    suggestions: list[dict[str, Any]] = []
    for sample in load_review_sample(root):
        candidates = transformed_by_video.get(sample["video_id"], [])
        parts: list[str] = []
        covered = 0
        flags: set[str] = set()
        for candidate in candidates:
            overlap = max(0, min(sample["end_ms"], candidate["end_ms"]) - max(sample["start_ms"], candidate["start_ms"]))
            if overlap <= 0:
                continue
            covered += overlap
            parts.append(candidate["text"])
            flags.update(candidate["quality_flags"])
        duration = max(1, sample["end_ms"] - sample["start_ms"])
        ratio = min(1.0, covered / duration)
        suggestions.append(
            {
                "segment_id": sample["segment_id"],
                "suggested_transcript": _join_text(parts),
                "suggestion_overlap_ratio": round(ratio, 4),
                "suggestion_status": "ready" if ratio >= 0.8 else "partial" if ratio > 0 else "missing",
                "suggestion_quality": "silver_srt_unverified",
                "suggestion_flags": sorted(flags),
            }
        )
    write_jsonl(root / "manifests" / "review_suggestions_v1.jsonl", suggestions)
