"""Independent human-gold task registry and immutable final-test freeze gate."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from .asr_router import POLICY
from .asr_workers import ModelSpec, model_identity
from .common import atomic_write_json, ensure_local_path, read_jsonl, sha256_file


def code_hashes(project: Path) -> dict[str, str]:
    files = sorted({p for directory in ("src", "scripts", "tests") for p in (project / directory).rglob("*")
                    if p.is_file() and p.suffix in {".py", ".sh"}})
    return {p.relative_to(project).as_posix(): sha256_file(p) for p in files}


def init_tasks(project: Path, destination: Path) -> dict[str, Any]:
    if destination.exists():
        raise FileExistsError("Final test task registry already exists")
    split_path = project / "data" / "manifests" / "split_draft_v1.json"
    members = json.loads(split_path.read_text(encoding="utf-8"))["members"]
    test = [r for r in members if r["split"] == "test"]
    if len(test) != 4 or len({r["recording_family"] for r in test}) != 4:
        raise ValueError("Expected four independent held-out test videos")
    value = {"schema_version": 1, "status": "尚未完成", "split_sha256": sha256_file(split_path),
        "annotation_namespace": "final_test_gold_v1", "local_only": True,
        "selection_rule": "Exhaustive human segmentation of all four videos after freeze; no model/error-based sampling",
        "tasks": [{**r, "status": "awaiting_blind_human_annotation", "reviewer_a": None, "reviewer_b": None} for r in test],
        "required_fields": ["segment_id", "video_id", "split", "clip_path", "start_ms", "end_ms", "reference_text",
                            "language_guess", "noise_label", "term_exposure", "text_validated", "adjudicated", "clip_sha256"],
        "labels": {"language_guess": ["en", "zh", "mixed", "other", "silence"],
                   "noise_label": ["clean", "noisy", "overlap"],
                   "term_exposure": ["seen", "unseen", "both", "none"]},
        "history_policy": "Append events to a NEW local history.jsonl; adjudicate in a separate export; never overwrite dev history",
        "blinding": "Transcribe audio without ASR predictions or SRT; second reviewer independently listens, then adjudicates disagreements",
        "coverage": "Include silence, English, mixed speech, long utterance boundaries and natural noise; retain all exclusions with reasons"}
    atomic_write_json(destination, value)
    return value


def freeze(project: Path, config_path: Path, train_term_inventory: Path, output: Path) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError("Frozen protocol is immutable")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    from .asr_workers import build_workers
    build_workers(project, config)  # Validation only: no processes, no model loading, no GPU use.
    inventory = json.loads(train_term_inventory.read_text(encoding="utf-8"))
    if inventory.get("source_splits") != ["train"] or not inventory.get("source_manifest_sha256"):
        raise ValueError("Term inventory must document train-only source and its manifest hash")
    models = {name: {**spec, **model_identity(ensure_local_path(project, spec["local_path"]))}
              for name, spec in config["models"].items()}
    sources = code_hashes(project)
    code_digest = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    result = {"schema_version": 1, "status": "frozen_before_test_inference", "code_sha256": code_digest,
        "source_files": sources, "models": models, "router_policy": POLICY,
        "decoding": {"batch_size": 1, "sensevoice": {"language": "auto", "use_itn": True},
                     "paraformer": {"hotword_weight": 10}, "baseline": {"hotword_weight": 0}},
        "config": config, "config_sha256": sha256_file(config_path),
        "lexicon_sha256": sha256_file(project / "terms" / "core_cs_ai_v1.json"),
        "train_term_inventory_sha256": sha256_file(train_term_inventory),
        "normalization": "NFKC+casefold; mixed=CJK chars+ASCII words; CER=alnum; historical aliases",
        "test_split_sha256": sha256_file(project / "data" / "manifests" / "split_draft_v1.json"),
        "comparisons": ["baseline", "hotword10", "automatic_hybrid"],
        "acceptance": "Report all aggregate and video/language/noise/term-exposure slices; no release verdict without human-reviewed results",
        "test_status": "尚未完成"}
    atomic_write_json(output, result)
    return result


def validate_final_inputs(project: Path, frozen: dict[str, Any], manifest: list[dict[str, Any]]) -> None:
    if frozen.get("status") != "frozen_before_test_inference" or code_hashes(project) != frozen["source_files"]:
        raise ValueError("Code changed after freeze; final test is blocked")
    if sha256_file(project / "terms" / "core_cs_ai_v1.json") != frozen["lexicon_sha256"]:
        raise ValueError("Lexicon changed after freeze")
    split = project / "data" / "manifests" / "split_draft_v1.json"
    if sha256_file(split) != frozen["test_split_sha256"]:
        raise ValueError("Split changed after freeze")
    for spec in frozen["models"].values():
        if model_identity(ensure_local_path(project, spec["local_path"]))["snapshot_sha256"] != spec["snapshot_sha256"]:
            raise ValueError("Model snapshot changed after freeze")
    allowed = {r["video_id"] for r in json.loads(split.read_text(encoding="utf-8"))["members"] if r["split"] == "test"}
    if not manifest or {r["video_id"] for r in manifest} != allowed:
        raise ValueError("Final gold must cover all four test videos")
    for record in manifest:
        if record["split"] != "test" or not record.get("text_validated") or not record.get("adjudicated"):
            raise ValueError("Final text must be independently human-reviewed and adjudicated")
        if record.get("language_guess") not in {"en", "zh", "mixed", "other", "silence"}:
            raise ValueError("Missing human language label")
        if record.get("noise_label") not in {"clean", "noisy", "overlap"}:
            raise ValueError("Missing human noise label")
        if record.get("term_exposure") not in {"seen", "unseen", "both", "none"}:
            raise ValueError("Missing frozen-train term exposure label")
        if sha256_file(ensure_local_path(project / "data", record["clip_path"])) != record["clip_sha256"]:
            raise ValueError("Final audio hash mismatch")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "freeze"])
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--output", required=True)
    parser.add_argument("--config")
    parser.add_argument("--train-term-inventory")
    args = parser.parse_args()
    root = args.project.resolve()
    output = ensure_local_path(root, args.output)
    if args.action == "init":
        result = init_tasks(root, output)
        print(json.dumps({"status": result["status"], "test_videos": len(result["tasks"])}, ensure_ascii=False))
    else:
        if not args.config or not args.train_term_inventory:
            parser.error("freeze requires --config and --train-term-inventory")
        freeze(root, ensure_local_path(root, args.config), ensure_local_path(root, args.train_term_inventory), output)
        print("Frozen; final test 尚未完成")


if __name__ == "__main__":
    main()
