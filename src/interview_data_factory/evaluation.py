from __future__ import annotations

import json
import math
import random
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .common import atomic_write_json, atomic_write_text, ensure_local_path, read_jsonl, relative_path, sha256_file, utc_now, write_jsonl
from .review_sample import _extract_clip, select_video_segments
from .teachers import levenshtein
from .terms import evaluate_term_recall

_CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_WORD = re.compile(r"[A-Za-z0-9_]+")


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def mixed_tokens(text: str) -> list[str]:
    return re.findall(r"[㐀-䶿一-鿿豈-﫿]|[A-Za-z0-9_]+", normalize_text(text))


def normalized_characters(text: str) -> list[str]:
    return [character for character in normalize_text(text) if character.isalnum()]


def sequence_levenshtein(left: list[str], right: list[str]) -> int:
    if len(left) < len(right):
        left, right = right, left
    previous = list(range(len(right) + 1))
    for left_index, left_token in enumerate(left, start=1):
        current = [left_index]
        for right_index, right_token in enumerate(right, start=1):
            current.append(min(current[-1] + 1, previous[right_index] + 1, previous[right_index - 1] + (left_token != right_token)))
        previous = current
    return previous[-1]


def edit_counts(reference: list[str], hypothesis: list[str]) -> tuple[int, int, int]:
    """Unit-cost alignment, returning substitutions, deletions and insertions.

    Equal-cost paths prefer diagonal, then deletion, then insertion. Keep just
    two rows so that splitting the error rate into causes needs no traceback.
    """
    previous = [(j, 0, 0, j) for j in range(len(hypothesis) + 1)]
    for i, ref in enumerate(reference, 1):
        current = [(i, 0, i, 0)]
        for j, hyp in enumerate(hypothesis, 1):
            distance, subs, dels, ins = previous[j - 1]
            cost = int(ref != hyp)
            best = (distance + cost, subs + cost, dels, ins)
            distance, subs, dels, ins = previous[j]
            if distance + 1 < best[0]:
                best = (distance + 1, subs, dels + 1, ins)
            distance, subs, dels, ins = current[-1]
            if distance + 1 < best[0]:
                best = (distance + 1, subs, dels, ins + 1)
            current.append(best)
        previous = current
    return previous[-1][1:]


def cluster_ratio_interval(groups: list[tuple[float, float]], draws: int, seed: int) -> tuple[list[float] | None, int]:
    """Percentile 95% CI for a ratio of totals, resampling whole clusters.

    For paired differences with a common denominator, pass the difference
    of the numerators for each cluster. Never resample the arms separately.
    """
    if type(draws) is not int or not 0 <= draws <= 100_000:
        raise ValueError("Invalid bootstrap count")
    if any(not math.isfinite(n) or not math.isfinite(d) or d < 0 for n, d in groups):
        raise ValueError("Invalid cluster totals")
    if len(groups) < 2 or not draws:
        return None, 0
    rng = random.Random(seed)
    values = []
    for _ in range(draws):
        numerator = denominator = 0
        for a, b in rng.choices(groups, k=len(groups)):
            numerator += a
            denominator += b
        if denominator:
            values.append(numerator / denominator)
    if not values:
        return None, 0
    values.sort()
    return [values[math.ceil(q * len(values)) - 1] for q in (.025, .975)], len(values)


def create_baseline_dataset(root: Path, ffmpeg: str, per_video: int = 8) -> dict[str, Any]:
    root = root.resolve()
    full_path = root / "manifests" / "baseline_eval_silver_v1.jsonl"
    smoke_path = root / "manifests" / "baseline_smoke_silver_v1.jsonl"
    protocol_path = root / "manifests" / "baseline_protocol_v1.json"
    clip_directory = root / "derived" / "baseline_audio_v1"
    if any(path.exists() for path in (full_path, smoke_path, protocol_path, clip_directory)):
        raise FileExistsError("Baseline dataset already exists; refusing to overwrite it")
    candidates = read_jsonl(root / "manifests" / "srt_segments_draft_v1.jsonl")
    eligible = [candidate for candidate in candidates if candidate["split"] in {"dev", "test"} and candidate["training_candidate"]]
    full_records = [
        {
            "segment_id": candidate["segment_id"],
            "video_id": candidate["video_id"],
            "split": candidate["split"],
            "audio_path": candidate["audio_path"],
            "start_ms": candidate["start_ms"],
            "end_ms": candidate["end_ms"],
            "reference_text": candidate["text"],
            "language_guess": candidate["language_guess"],
            "reference_quality": "silver_srt_unverified",
        }
        for candidate in eligible
    ]
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for candidate in eligible:
        grouped[candidate["video_id"]].append(candidate)
    smoke_records: list[dict[str, Any]] = []
    for video_id in sorted(grouped):
        for candidate, reason in select_video_segments(grouped[video_id], per_video, seed="baseline-smoke-v1"):
            source = ensure_local_path(root, candidate["audio_path"])
            clip = clip_directory / f"{candidate['segment_id']}.wav"
            _extract_clip(ffmpeg, source, clip, candidate["start_ms"], candidate["end_ms"])
            smoke_records.append(
                {
                    "segment_id": candidate["segment_id"],
                    "video_id": video_id,
                    "split": candidate["split"],
                    "audio_path": candidate["audio_path"],
                    "clip_path": relative_path(root, clip),
                    "start_ms": candidate["start_ms"],
                    "end_ms": candidate["end_ms"],
                    "reference_text": candidate["text"],
                    "language_guess": candidate["language_guess"],
                    "sample_reason": reason,
                    "reference_quality": "silver_srt_unverified",
                }
            )
    write_jsonl(full_path, full_records)
    write_jsonl(smoke_path, smoke_records)
    protocol = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "reference_quality": "silver_srt_unverified",
        "is_human_gold": False,
        "full_eval_count": len(full_records),
        "smoke_eval_count": len(smoke_records),
        "per_video_smoke_count": per_video,
        "split_counts": dict(Counter(record["split"] for record in full_records)),
        "source_split_sha256": sha256_file(root / "manifests" / "split_draft_v1.json"),
        "metrics": ["mixed_token_error_rate", "character_error_rate", "english_wer", "chinese_cer", "exact_match_rate", "term_occurrence_recall", "rtf"],
        "warning": "Silver references measure consistency with supplied SRT, not true human-gold accuracy.",
    }
    atomic_write_json(protocol_path, protocol)
    return protocol


def _load_predictions(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    predictions: dict[str, dict[str, Any]] = {}
    metadata: dict[str, str] = {}
    for record in read_jsonl(path):
        segment_id = record["segment_id"]
        if segment_id in predictions:
            raise ValueError(f"Duplicate prediction: {segment_id}")
        predictions[segment_id] = record
        signature = f"{record['model_id']}@{record['model_revision']}"
        if metadata.get("signature") not in (None, signature):
            raise ValueError("Prediction file mixes model versions")
        metadata["signature"] = signature
    return predictions, metadata


def evaluate_predictions(root: Path, manifest_path: str | Path, prediction_path: str | Path, output_directory: str | Path) -> dict[str, Any]:
    root = root.resolve()
    from .common import ensure_local_path

    manifest = read_jsonl(ensure_local_path(root, manifest_path))
    predictions, metadata = _load_predictions(ensure_local_path(root, prediction_path))
    output = ensure_local_path(root, output_directory)
    rows: list[dict[str, Any]] = []
    totals = Counter()
    language_totals: dict[str, Counter] = defaultdict(Counter)
    for reference in manifest:
        prediction = predictions.get(reference["segment_id"], {"text": ""})
        hypothesis = prediction.get("text", "")
        reference_tokens = mixed_tokens(reference["reference_text"])
        hypothesis_tokens = mixed_tokens(hypothesis)
        reference_characters = normalized_characters(reference["reference_text"])
        hypothesis_characters = normalized_characters(hypothesis)
        token_distance = sequence_levenshtein(reference_tokens, hypothesis_tokens)
        character_distance = levenshtein("".join(reference_characters), "".join(hypothesis_characters))
        exact = normalize_text(reference["reference_text"]) == normalize_text(hypothesis)
        row = {
            "segment_id": reference["segment_id"],
            "video_id": reference["video_id"],
            "split": reference["split"],
            "language_guess": reference["language_guess"],
            "reference_text": reference["reference_text"],
            "hypothesis_text": hypothesis,
            "reference_token_count": len(reference_tokens),
            "token_distance": token_distance,
            "reference_character_count": len(reference_characters),
            "character_distance": character_distance,
            "exact_match": exact,
            "latency_s": prediction.get("latency_s"),
        }
        rows.append(row)
        totals["segments"] += 1
        totals["token_distance"] += token_distance
        totals["reference_tokens"] += len(reference_tokens)
        totals["character_distance"] += character_distance
        totals["reference_characters"] += len(reference_characters)
        totals["exact_matches"] += int(exact)
        totals["missing_predictions"] += int(reference["segment_id"] not in predictions)
        if prediction.get("latency_s") is not None:
            totals["latency_s"] += float(prediction["latency_s"])
            totals["audio_s"] += (reference["end_ms"] - reference["start_ms"]) / 1000
        language = reference["language_guess"]
        language_totals[language]["token_distance"] += token_distance
        language_totals[language]["reference_tokens"] += len(reference_tokens)
        language_totals[language]["character_distance"] += character_distance
        language_totals[language]["reference_characters"] += len(reference_characters)
        language_totals[language]["segments"] += 1
    metrics = {
        "mixed_token_error_rate": totals["token_distance"] / max(1, totals["reference_tokens"]),
        "character_error_rate": totals["character_distance"] / max(1, totals["reference_characters"]),
        "exact_match_rate": totals["exact_matches"] / max(1, totals["segments"]),
        "missing_prediction_count": totals["missing_predictions"],
        "rtf": totals["latency_s"] / totals["audio_s"] if totals["audio_s"] else None,
        "by_language": {
            language: {
                "segments": counts["segments"],
                "mixed_token_error_rate": counts["token_distance"] / max(1, counts["reference_tokens"]),
                "character_error_rate": counts["character_distance"] / max(1, counts["reference_characters"]),
            }
            for language, counts in sorted(language_totals.items())
        },
    }
    result = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "model": metadata["signature"],
        "reference_quality": next((record.get("reference_quality") for record in manifest if record.get("reference_quality")), "silver_srt_unverified"),
        "is_human_gold_accuracy": any(record.get("reference_quality") in {"gold", "gold_human", "gold_human_text"} for record in manifest),
        "segment_count": len(rows),
        "metrics": metrics,
        "term_occurrence": evaluate_term_recall(rows, root.parent / "terms" / "core_cs_ai_v1.json"),
    }
    write_jsonl(output / "error_alignment.jsonl", sorted(rows, key=lambda row: (-row["token_distance"], row["segment_id"])))
    atomic_write_json(output / "metrics.json", result)
    lines = [
        "# ASR 基线评测报告",
        "",
        "> 当前参考文本为软件 SRT 银标，结果不是人工金标准确率。",
        "",
        f"- 模型：`{metadata['signature']}`",
        f"- 片段数：{len(rows)}",
        f"- 混合 Token Error Rate：{metrics['mixed_token_error_rate']:.4f}",
        f"- Character Error Rate：{metrics['character_error_rate']:.4f}",
        f"- Exact Match：{metrics['exact_match_rate']:.4f}",
        f"- 缺失预测：{metrics['missing_prediction_count']}",
        f"- 术语出现级召回：{result['term_occurrence']['recall'] if result['term_occurrence'] else '无词表'}",
        f"- RTF：{metrics['rtf'] if metrics['rtf'] is not None else '未记录'}",
        "",
        "详细逐段对齐见 `error_alignment.jsonl`。",
    ]
    atomic_write_text(output / "report.md", "\n".join(lines) + "\n")
    analysis = [
        "# 基线错误分析",
        "",
        "> 参考文本为软件 SRT，差异也可能来自字幕错误，需人工听审后再归因。",
        "",
        "## 按语言切片",
        "",
        "| 语言 | 片段数 | 混合 Token Error Rate | Character Error Rate |",
        "|---|---:|---:|---:|",
    ]
    for language, values in metrics["by_language"].items():
        analysis.append(f"| {language} | {values['segments']} | {values['mixed_token_error_rate']:.4f} | {values['character_error_rate']:.4f} |")
    if result["term_occurrence"]:
        occurrence = result["term_occurrence"]
        analysis.extend(["", "## 术语召回较低的条目", "", "| 术语 | 参考出现次数 | 正确次数 | 召回 |", "|---|---:|---:|---:|"])
        missed = sorted(occurrence["by_term"], key=lambda item: (item["recall"], -item["reference_occurrences"], item["canonical"]))
        for term in missed[:15]:
            analysis.append(f"| {term['canonical']} | {term['reference_occurrences']} | {term['matched_occurrences']} | {term['recall']:.3f} |")
    analysis.extend(["", "## 编辑距离较高的片段", ""])
    for row in sorted(rows, key=lambda item: (-item["token_distance"], item["segment_id"]))[:20]:
        reference_text = row["reference_text"].replace("|", "\\|").replace("\n", " ")
        hypothesis_text = row["hypothesis_text"].replace("|", "\\|").replace("\n", " ")
        analysis.extend(
            [
                f"### `{row['segment_id']}`",
                "",
                f"- 距离：{row['token_distance']}；语言：{row['language_guess']}",
                f"- 参考：{reference_text}",
                f"- 预测：{hypothesis_text}",
                "",
            ]
        )
    atomic_write_text(output / "error_analysis.md", "\n".join(analysis) + "\n")
    return result
