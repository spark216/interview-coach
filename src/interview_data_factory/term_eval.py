from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .common import atomic_write_json, ensure_local_path, read_jsonl, relative_path, utc_now, write_jsonl
from .review_sample import _extract_clip
from .terms import _count_alias


def create_term_dev_dataset(root: Path, ffmpeg: str) -> dict[str, Any]:
    root = root.resolve()
    destination = root / "manifests" / "term_dev_v1.jsonl"
    summary_path = root / "manifests" / "term_dev_summary_v1.json"
    clip_directory = root / "derived" / "term_dev_audio_v1"
    if destination.exists() or summary_path.exists() or clip_directory.exists():
        raise FileExistsError("Term dev dataset already exists; refusing to overwrite it")
    lexicon_path = root.parent / "terms" / "core_cs_ai_v1.json"
    import json

    document = json.loads(lexicon_path.read_text(encoding="utf-8"))
    aliases = [(term["canonical"], term.get("aliases", [term["canonical"]])) for term in document["terms"]]
    candidates = read_jsonl(root / "manifests" / "srt_segments_draft_v1.jsonl")
    records: list[dict[str, Any]] = []
    term_counts = Counter()
    for candidate in candidates:
        if candidate["split"] != "dev" or not candidate["training_candidate"]:
            continue
        matched: list[str] = []
        occurrence_count = 0
        for canonical, term_aliases in aliases:
            count = sum(_count_alias(candidate["text"], alias) for alias in term_aliases)
            if count:
                matched.append(canonical)
                occurrence_count += count
                term_counts[canonical] += count
        if not matched:
            continue
        clip = clip_directory / f"{candidate['segment_id']}.wav"
        source = ensure_local_path(root, candidate["audio_path"])
        _extract_clip(ffmpeg, source, clip, candidate["start_ms"], candidate["end_ms"])
        records.append(
            {
                "segment_id": candidate["segment_id"],
                "video_id": candidate["video_id"],
                "split": "dev",
                "audio_path": candidate["audio_path"],
                "clip_path": relative_path(root, clip),
                "start_ms": candidate["start_ms"],
                "end_ms": candidate["end_ms"],
                "reference_text": candidate["text"],
                "language_guess": candidate["language_guess"],
                "reference_quality": "silver_srt_unverified",
                "matched_terms": matched,
                "term_reference_occurrences": occurrence_count,
                "sample_reason": "term_dense",
            }
        )
    write_jsonl(destination, records)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "lexicon_version": document["version"],
        "segment_count": len(records),
        "term_reference_occurrences": sum(record["term_reference_occurrences"] for record in records),
        "unique_term_count": len(term_counts),
        "term_counts": dict(term_counts.most_common()),
        "duration_s": sum((record["end_ms"] - record["start_ms"]) / 1000 for record in records),
        "video_counts": dict(Counter(record["video_id"] for record in records)),
        "reference_quality": "silver_srt_unverified",
        "test_data_included": False,
    }
    atomic_write_json(summary_path, summary)
    return summary
