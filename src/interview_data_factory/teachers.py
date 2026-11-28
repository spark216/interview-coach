from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any, Protocol

from .common import atomic_write_json, ensure_local_path, read_jsonl, utc_now, write_jsonl
from .vad import segments_path


class TeacherAdapter(Protocol):
    model_id: str
    model_revision: str

    def transcribe(self, segment: dict[str, Any]) -> str:
        ...


def normalize_for_comparison(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(character for character in normalized if character.isalnum())


def levenshtein(left: str, right: str) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_character in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_character in enumerate(right, start=1):
            current.append(
                min(
                    current[-1] + 1,
                    previous[right_index] + 1,
                    previous[right_index - 1] + (left_character != right_character),
                )
            )
        previous = current
    return previous[-1]


def _load_teacher(root: Path, value: str | Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    path = ensure_local_path(root, value)
    records = read_jsonl(path)
    predictions: dict[str, dict[str, Any]] = {}
    metadata: dict[str, str] = {}
    for record in records:
        missing = {"segment_id", "text", "model_id", "model_revision"} - record.keys()
        if missing:
            raise ValueError(f"Teacher record is missing fields {sorted(missing)} in {path}")
        segment_id = str(record["segment_id"])
        if segment_id in predictions:
            raise ValueError(f"Duplicate teacher prediction for {segment_id} in {path}")
        predictions[segment_id] = record
        signature = f"{record['model_id']}@{record['model_revision']}"
        if metadata.get("signature") not in (None, signature):
            raise ValueError(f"Teacher file mixes model versions: {path}")
        metadata["signature"] = signature
    return predictions, metadata


def compare_teachers(
    root: Path,
    teacher_a_path: str | Path,
    teacher_b_path: str | Path,
    accept_threshold: float | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    segments = read_jsonl(segments_path(root))
    teacher_a, metadata_a = _load_teacher(root, teacher_a_path)
    teacher_b, metadata_b = _load_teacher(root, teacher_b_path)
    comparisons: list[dict[str, Any]] = []
    for segment in segments:
        segment_id = segment["segment_id"]
        prediction_a = teacher_a.get(segment_id)
        prediction_b = teacher_b.get(segment_id)
        text_a = prediction_a["text"] if prediction_a else ""
        text_b = prediction_b["text"] if prediction_b else ""
        normalized_a = normalize_for_comparison(text_a)
        normalized_b = normalize_for_comparison(text_b)
        distance = levenshtein(normalized_a, normalized_b)
        disagreement = distance / max(1, len(normalized_a), len(normalized_b))
        missing = prediction_a is None or prediction_b is None
        if accept_threshold is None:
            label_quality = "needs_review"
        else:
            label_quality = "needs_review" if missing or disagreement > accept_threshold else "silver_candidate"
        comparisons.append(
            {
                "schema_version": 1,
                "segment_id": segment_id,
                "video_id": segment["video_id"],
                "text_a": text_a,
                "text_b": text_b,
                "model_a": metadata_a["signature"],
                "model_b": metadata_b["signature"],
                "missing_prediction": missing,
                "edit_distance": distance,
                "disagreement": disagreement,
                "label_quality": label_quality,
            }
        )
    extra_a = sorted(set(teacher_a) - {segment["segment_id"] for segment in segments})
    extra_b = sorted(set(teacher_b) - {segment["segment_id"] for segment in segments})
    output_directory = root / "derived" / "teacher_comparison_v1"
    write_jsonl(output_directory / "teacher_comparison_v1.jsonl", comparisons)
    review_queue = sorted(comparisons, key=lambda item: (-item["disagreement"], item["segment_id"]))
    write_jsonl(output_directory / "review_queue_v1.jsonl", review_queue)
    disagreements = [item["disagreement"] for item in comparisons]
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "model_a": metadata_a["signature"],
        "model_b": metadata_b["signature"],
        "segment_count": len(comparisons),
        "missing_prediction_count": sum(item["missing_prediction"] for item in comparisons),
        "mean_disagreement": sum(disagreements) / max(1, len(disagreements)),
        "silver_candidate_count": sum(item["label_quality"] == "silver_candidate" for item in comparisons),
        "accept_threshold": accept_threshold,
        "threshold_calibration_required": True,
        "extra_segment_ids_a": extra_a,
        "extra_segment_ids_b": extra_b,
    }
    atomic_write_json(output_directory / "summary.json", summary)
    return summary
