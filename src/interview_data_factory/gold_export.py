from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .common import atomic_write_json, read_jsonl, utc_now, write_jsonl
from .gold import load_gold_sample


def export_gold(root: Path) -> dict[str, Any]:
    root = root.resolve()
    sample = {record["segment_id"]: record for record in load_gold_sample(root)}
    annotations = read_jsonl(root / "annotations" / "gold_v1" / "latest.jsonl")
    accepted: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for annotation in annotations:
        segment_id = annotation["segment_id"]
        if segment_id not in sample:
            excluded.append({"segment_id": segment_id, "reason": "historical_candidate"})
            continue
        decision = annotation["annotation"]["decision"]
        transcript = annotation["annotation"]["transcript"].strip()
        if decision not in {"keep", "edit"} or not transcript:
            excluded.append({"segment_id": segment_id, "reason": decision if decision else "empty_transcript"})
            continue
        candidate = sample[segment_id]
        accepted.append(
            {
                "segment_id": segment_id,
                "video_id": candidate["video_id"],
                "split": candidate["split"],
                "audio_path": candidate["audio_path"],
                "clip_path": candidate["clip_path"],
                "start_ms": annotation["annotation"]["start_ms"],
                "end_ms": annotation["annotation"]["end_ms"],
                "reference_text": transcript,
                "language_guess": candidate["language_guess"],
                "speaker_role": annotation["annotation"]["speaker_role"],
                "language_type": annotation["annotation"]["language_type"],
                "overlap": annotation["annotation"]["overlap"],
                "terms": annotation["annotation"]["terms"] or candidate.get("matched_terms", []),
                "sample_reason": candidate["gold_reason"],
                "source_segment_hash": candidate["source_segment_hash"],
                "annotation_revision": annotation["revision"],
                "reference_quality": "gold_human_text",
                "role_metadata_validated": annotation["annotation"]["speaker_role"] != "unknown" and annotation["annotation"]["language_type"] != "unknown",
                "text_validated": True,
            }
        )
    destination = root / "manifests" / "gold_dev_v1.jsonl"
    summary_path = root / "manifests" / "gold_dev_summary_v1.json"
    if destination.exists() or summary_path.exists():
        raise FileExistsError("Gold dev export already exists; refusing to overwrite it")
    write_jsonl(destination, accepted)
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "candidate_count": len(sample),
        "accepted_count": len(accepted),
        "excluded_count": len(excluded),
        "excluded": excluded,
        "decision_counts": dict(Counter(record["annotation"]["decision"] for record in annotations if record["segment_id"] in sample)),
        "unknown_speaker_count": sum(record["speaker_role"] == "unknown" for record in accepted),
        "unknown_language_count": sum(record["language_type"] == "unknown" for record in accepted),
        "reference_quality": "gold_human_text",
        "contains_test": False,
    }
    atomic_write_json(summary_path, summary)
    return summary
