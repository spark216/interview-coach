from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .audio import load_audio_manifest
from .common import atomic_write_json, ensure_local_path, find_tool, read_jsonl, relative_path, sha256_file, utc_now, write_jsonl
from .review_sample import _extract_clip, _segment_hash, _waveform
from .terms import _count_alias

GOLD_SAMPLE_NAME = "gold_sample_v1.jsonl"


def gold_sample_path(root: Path) -> Path:
    return root / "manifests" / GOLD_SAMPLE_NAME


def load_gold_sample(root: Path) -> list[dict[str, Any]]:
    path = gold_sample_path(root)
    if not path.is_file():
        raise FileNotFoundError(f"Gold sample does not exist: {path}")
    return read_jsonl(path)


def _term_count(text: str, aliases: list[tuple[str, list[str]]]) -> int:
    return sum(_count_alias(text, alias) for _, term_aliases in aliases for alias in term_aliases)


def _select_six(candidates: list[dict[str, Any]], aliases: list[tuple[str, list[str]]]) -> list[tuple[dict[str, Any], str]]:
    selected: dict[str, tuple[dict[str, Any], str]] = {}

    def add(candidate: dict[str, Any], reason: str) -> None:
        selected.setdefault(candidate["segment_id"], (candidate, reason))

    english = sorted(
        [candidate for candidate in candidates if candidate["language_guess"] in {"en", "mixed"}],
        key=lambda item: (item["start_ms"], -_term_count(item["text"], aliases)),
    )
    for candidate in english[:2]:
        add(candidate, "英文/中英混合表达")

    term_ranked = sorted(
        [candidate for candidate in candidates if candidate["segment_id"] not in selected],
        key=lambda item: (-_term_count(item["text"], aliases), item["end_ms"] - item["start_ms"]),
    )
    for candidate in term_ranked[:2]:
        add(candidate, "术语密集片段")

    remaining = [candidate for candidate in candidates if candidate["segment_id"] not in selected]
    if remaining:
        add(max(remaining, key=lambda item: item["end_ms"] - item["start_ms"]), "长片段/边界复核")
    remaining = [candidate for candidate in candidates if candidate["segment_id"] not in selected]
    if remaining:
        add(min(remaining, key=lambda item: item["end_ms"] - item["start_ms"]), "短片段/口语复核")
    remaining = [candidate for candidate in candidates if candidate["segment_id"] not in selected]
    if remaining:
        add(remaining[0], "视频开头/流程复核")
    return list(selected.values())[:6]


def create_gold_sample(root: Path, per_video: int = 6) -> dict[str, Any]:
    if per_video != 6:
        raise ValueError("The initial gold protocol uses 6 segments per video")
    root = root.resolve()
    destination = gold_sample_path(root)
    clip_directory = root / "derived" / "gold_audio_v1"
    if destination.exists() or clip_directory.exists():
        raise FileExistsError("Gold sample already exists; refusing to overwrite it")
    import json as json_module

    document = json_module.loads((root.parent / "terms" / "core_cs_ai_v1.json").read_text(encoding="utf-8"))
    aliases = [(term["canonical"], term.get("aliases", [term["canonical"]])) for term in document["terms"]]
    candidates = [record for record in read_jsonl(root / "manifests" / "srt_segments_draft_v1.jsonl") if record["split"] == "dev" and record["training_candidate"]]
    audio = {record["video_id"]: record for record in load_audio_manifest(root)}
    split = json.loads((root / "manifests" / "split_draft_v1.json").read_text(encoding="utf-8"))
    split_by_video = {member["video_id"]: member["split"] for member in split["members"]}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        grouped.setdefault(candidate["video_id"], []).append(candidate)

    sample: list[dict[str, Any]] = []
    for video_id in sorted(grouped):
        for candidate, reason in _select_six(grouped[video_id], aliases):
            source = ensure_local_path(root, candidate["audio_path"])
            clip = clip_directory / f"{candidate['segment_id']}.wav"
            _extract_clip(find_tool("ffmpeg"), source, clip, candidate["start_ms"], candidate["end_ms"])
            sample.append(
                {
                    "segment_id": candidate["segment_id"],
                    "video_id": video_id,
                    "audio_path": candidate["audio_path"],
                    "clip_path": relative_path(root, clip),
                    "clip_sha256": sha256_file(clip),
                    "clip_duration_s": (candidate["end_ms"] - candidate["start_ms"]) / 1000,
                    "source_wav_duration_s": audio[video_id]["duration_s"],
                    "source_audio_start_time_s": audio[video_id].get("source_audio_start_time_s"),
                    "start_ms": candidate["start_ms"],
                    "end_ms": candidate["end_ms"],
                    "split": split_by_video[video_id],
                    "sample_reason": reason,
                    "gold_reason": reason,
                    "matched_terms": [canonical for canonical, term_aliases in aliases if any(_count_alias(candidate["text"], alias) for alias in term_aliases)],
                    "suggested_transcript": candidate["text"],
                    "suggestion_overlap_ratio": 1.0,
                    "suggestion_status": "ready",
                    "suggestion_quality": "silver_srt_unverified",
                    "source_segment_hash": _segment_hash(candidate),
                    "label_quality": "gold_candidate",
                    "language_guess": candidate["language_guess"],
                    "source_path": audio[video_id]["source_path"],
                    "waveform": _waveform(clip),
                }
            )
    write_jsonl(destination, sample)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "sample_count": len(sample),
        "per_video": per_video,
        "video_counts": dict(Counter(record["video_id"] for record in sample)),
        "reason_counts": dict(Counter(record["gold_reason"] for record in sample)),
        "language_counts": dict(Counter(record["language_guess"] for record in sample)),
        "label_quality": "gold_candidate",
        "contains_test": False,
    }
    atomic_write_json(root / "manifests" / "gold_sample_summary_v1.json", summary)
    return summary
