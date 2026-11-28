"""Same historical normalization, with cascade-safe provenance and operational metrics."""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .common import atomic_write_json, ensure_local_path, read_jsonl, sha256_file
from .evaluation import mixed_tokens, normalized_characters, sequence_levenshtein
from .terms import _count_alias, evaluate_term_recall
from .evaluation_helpers import normalize_for_terms


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = (len(ordered) - 1) * fraction
    lower = math.floor(index)
    upper = math.ceil(index)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def score(manifest: list[dict[str, Any]], predictions: list[dict[str, Any]], terms: Path,
          timing_scope: str = "end_to_end") -> dict[str, Any]:
    expected = {r["segment_id"] for r in manifest}
    predicted = {r["segment_id"]: r for r in predictions}
    if not manifest or len(expected) != len(manifest) or len(predicted) != len(predictions):
        raise ValueError("Empty manifest or duplicate segment IDs")
    if predicted.keys() - expected:
        raise ValueError("Unexpected predictions outside the fixed manifest")
    versions: dict[str, set[str]] = defaultdict(set)
    rows = []
    for ref in manifest:
        prediction = predicted.get(ref["segment_id"], {})
        if "reference_text" in prediction and prediction["reference_text"] != ref["reference_text"]:
            raise ValueError("Cached alignment reference differs from gold manifest")
        hyp = prediction.get("text", prediction.get("hypothesis_text", ""))
        if not isinstance(hyp, str):
            raise ValueError("Prediction text must be a string")
        for candidate in prediction.get("candidates", [prediction]):
            if candidate.get("model_id"):
                versions[candidate["model_id"]].add(candidate.get("model_revision", "unknown"))
        latency = prediction.get("latency_s")
        if latency is not None and (not math.isfinite(latency) or latency < 0):
            raise ValueError("Invalid latency")
        rt, ht = mixed_tokens(ref["reference_text"]), mixed_tokens(hyp)
        rc, hc = normalized_characters(ref["reference_text"]), normalized_characters(hyp)
        rows.append({**ref, "hypothesis_text": hyp, "reference_token_count": len(rt),
            "token_distance": sequence_levenshtein(rt, ht), "reference_character_count": len(rc),
            "character_distance": sequence_levenshtein(rc, hc), "latency_s": latency,
            "audio_s": (ref["end_ms"] - ref["start_ms"]) / 1000,
            "failed": not prediction or prediction.get("status") == "failed", "empty": not hyp.strip(),
            "language_prediction": prediction.get("language_guess"),
            "fallback_used": prediction.get("fallback_used")})
    if any(len(values) > 1 for values in versions.values()):
        raise ValueError("Model revision drift within one evaluation")
    lexicon = json.loads(terms.read_text(encoding="utf-8"))["terms"] if terms.is_file() else []

    def aggregate(group: list[dict[str, Any]]) -> dict[str, Any]:
        tokens = sum(r["reference_token_count"] for r in group)
        characters = sum(r["reference_character_count"] for r in group)
        latencies = [r["latency_s"] for r in group if r["latency_s"] is not None]
        false_occurrences, false_segments = 0, 0
        for row in group:
            count = 0
            for term in lexicon:
                aliases = term.get("aliases", [term["canonical"]])
                reference_count = sum(_count_alias(normalize_for_terms(row["reference_text"]), a) for a in aliases)
                hypothesis_count = sum(_count_alias(normalize_for_terms(row["hypothesis_text"]), a) for a in aliases)
                if not reference_count:
                    count += hypothesis_count
            false_occurrences += count
            false_segments += bool(count)
        timed_audio = sum(r["audio_s"] for r in group if r["latency_s"] is not None)
        english = [r for r in group if r["language_guess"] == "en"]
        chinese = [r for r in group if r["language_guess"] == "zh"]
        english_tokens = sum(r["reference_token_count"] for r in english)
        chinese_chars = sum(r["reference_character_count"] for r in chinese)
        validated_lid = [r for r in group if r.get("language_type") in {"english_intro", "zh_tech", "code_switch"}
                         and r["language_prediction"] is not None]
        lid_map = {"english_intro": "en", "zh_tech": "zh", "code_switch": "mixed"}
        return {"segments": len(group), "reference_tokens": tokens, "reference_characters": characters,
            "mixed_token_error_rate": sum(r["token_distance"] for r in group) / tokens if tokens else None,
            "character_error_rate": sum(r["character_distance"] for r in group) / characters if characters else None,
            "english_wer": sum(r["token_distance"] for r in english) / english_tokens if english_tokens else None,
            "chinese_cer": sum(r["character_distance"] for r in chinese) / chinese_chars if chinese_chars else None,
            "term_occurrence": evaluate_term_recall(group, terms),
            "hotword_false_occurrences": false_occurrences if lexicon else None,
            "hotword_false_segment_rate": false_segments / len(group) if lexicon else None,
            "hotword_false_definition": "lexicon term predicted in a segment where reference contains no alias; diagnostic, not causal attribution",
            "rtf": sum(latencies) / timed_audio if timed_audio else None,
            "latency_p50_s": percentile(latencies, 0.5), "latency_p95_s": percentile(latencies, 0.95),
            "timed_segments": len(latencies), "failure_rate": sum(r["failed"] for r in group) / len(group),
            "empty_text_rate": sum(r["empty"] for r in group) / len(group),
            "language_error_rate": sum(r["language_prediction"] != lid_map[r["language_type"]] for r in validated_lid) / len(validated_lid) if validated_lid else None,
            "language_validated_segments": len(validated_lid)}

    slices = {}
    for field in ("video_id", "language_guess", "noise_label", "term_exposure"):
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[row.get(field) or "unannotated"].append(row)
        slices[field] = {value: aggregate(group) for value, group in sorted(grouped.items())}
    return {"schema_version": 1, "timing_scope": timing_scope, "model_versions": {k: sorted(v) for k, v in versions.items()},
            "normalization": "historical NFKC+casefold; CJK characters+ASCII words; alnum CER",
            "metrics": aggregate(rows), "slices": slices,
            "limitations": ["Historical language_guess is not fully human validated; language slices are descriptive.",
                            "Absent noise/term-exposure labels remain unannotated.",
                            "Legacy files do not distinguish runtime failure from successful output."]}


def replay_gold(project: Path, output: Path) -> dict[str, Any]:
    root = project / "data"
    manifest_path = root / "manifests" / "gold_dev_v1.jsonl"
    manifest = read_jsonl(manifest_path)
    if len(manifest) != 23 or any(r["split"] != "dev" or not r.get("text_validated") for r in manifest):
        raise ValueError("Expected the fixed 23 human-gold dev segments")
    runs = {"baseline": "gold_paraformer_baseline_v1", "hotword10": "gold_paraformer_hotword10_v1", "sensevoice": "gold_sensevoice_v1"}
    sources, missing = {}, []
    for name, run in runs.items():
        folder = root / "derived" / "evaluations" / run
        path = folder / "predictions.jsonl"
        if not path.is_file():
            path = folder / "error_alignment.jsonl"
        if not path.is_file():
            missing.append(str(folder.relative_to(project)))
        else:
            sources[name] = path
    result: dict[str, Any] = {"status": "blocked_missing_predictions" if missing else "replayed",
        "missing_runs": missing, "manifest_sha256": sha256_file(manifest_path), "segments": len(manifest),
        "clips_present": sum(ensure_local_path(root, r["clip_path"]).is_file() for r in manifest),
        "reference_tokens": sum(len(mixed_tokens(r["reference_text"])) for r in manifest),
        "reference_characters": sum(len(normalized_characters(r["reference_text"])) for r in manifest),
        "scope": "cached_dev_replay; label-based oracle is not automatic routing and its timing excludes LID"}
    if not missing:
        predictions = {name: read_jsonl(path) for name, path in sources.items()}
        expected_ids = {r["segment_id"] for r in manifest}
        if any(len(rows) != 23 or {r["segment_id"] for r in rows} != expected_ids for rows in predictions.values()):
            raise ValueError("Incomplete or mismatched cached dev predictions")
        index = {name: {r["segment_id"]: r for r in rows} for name, rows in predictions.items()}
        predictions["oracle_hybrid"] = [index["sensevoice" if r["language_guess"] == "en" else "hotword10"][r["segment_id"]] for r in manifest]
        result["runs"] = {name: score(manifest, rows, project / "terms" / "core_cs_ai_v1.json", "cached_selected_model_only") for name, rows in predictions.items()}
        expected = json.loads((project / "experiments" / "hybrid_evaluation_summary.json").read_text(encoding="utf-8"))["hybrid_en_only"]
        result["matches_historical_hybrid"] = all(math.isclose(result["runs"]["oracle_hybrid"]["metrics"][key], expected[key], abs_tol=1e-12)
                                                    for key in ("mixed_token_error_rate", "character_error_rate"))
        historical = json.loads((project / "experiments" / "gold_evaluation_summary.json").read_text(encoding="utf-8"))["runs"]
        hybrid_summary = json.loads((project / "experiments" / "hybrid_evaluation_summary.json").read_text(encoding="utf-8"))
        expectations = {"baseline": historical[0], "hotword10": historical[1],
                        "sensevoice": hybrid_summary["sensevoice_all"], "oracle_hybrid": expected}
        result["historical_comparison"] = {}
        for name, prior in expectations.items():
            current = result["runs"][name]["metrics"]
            differences = {key: current[key] - prior[key] for key in ("mixed_token_error_rate", "character_error_rate")}
            differences["term_recall"] = current["term_occurrence"]["recall"] - prior["term_recall"]
            result["historical_comparison"][name] = {"absolute_deltas": differences,
                "matches": all(abs(v) <= 1e-12 for v in differences.values())}
        result["matches_all_historical_runs"] = all(r["matches"] for r in result["historical_comparison"].values())
        result["source_sha256"] = {name: sha256_file(path) for name, path in sources.items()}
    if output.exists():
        raise FileExistsError("Refusing to overwrite replay report")
    atomic_write_json(output, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--output", required=True)
    parser.add_argument("--manifest")
    parser.add_argument("--predictions")
    parser.add_argument("--frozen", help="Required immutable protocol for any final test scoring")
    args = parser.parse_args()
    project = args.project.resolve()
    output = ensure_local_path(project, args.output)
    if args.manifest and args.predictions:
        if output.exists():
            raise FileExistsError("Use a new evaluation output")
        manifest = ensure_local_path(project / "data", args.manifest)
        predictions = ensure_local_path(project / "data", args.predictions)
        references, hypotheses = read_jsonl(manifest), read_jsonl(predictions)
        if any(r.get("split") == "test" for r in references):
            if not args.frozen:
                raise ValueError("Final test scoring requires --frozen and adjudicated human labels")
            from .final_test import validate_final_inputs
            frozen = json.loads(ensure_local_path(project, args.frozen).read_text(encoding="utf-8"))
            validate_final_inputs(project, frozen, references)
            accepted_models = {s["model_id"]: s["weights_sha256"] for s in frozen["models"].values()}
            if {p["segment_id"] for p in hypotheses} != {r["segment_id"] for r in references}:
                raise ValueError("Final prediction set must cover every gold segment")
            for prediction in hypotheses:
                if prediction.get("debug") or prediction.get("language_hint") is not None:
                    raise ValueError("Final predictions cannot use debug language hints")
                for candidate in prediction.get("candidates", [prediction]):
                    if accepted_models.get(candidate.get("model_id")) != candidate.get("model_revision"):
                        raise ValueError("Final prediction model revision differs from freeze")
        result = score(references, hypotheses, project / "terms" / "core_cs_ai_v1.json")
        result.update(manifest_sha256=sha256_file(manifest), predictions_sha256=sha256_file(predictions))
        atomic_write_json(output, result)
    elif args.manifest or args.predictions:
        raise ValueError("Pass both manifest and predictions")
    else:
        result = replay_gold(project, output)
    print(json.dumps({k: v for k, v in result.items() if k not in {"runs", "slices"}}, ensure_ascii=False, indent=2))
    if result.get("status") == "blocked_missing_predictions" or result.get("matches_all_historical_runs") is False:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
