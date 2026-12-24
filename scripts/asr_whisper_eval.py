"""Run frozen synthetic ASR requests offline. Scoring is a separate command."""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_context_transport import CONTEXT_VERSION, validate_wire_context
from interview_data_factory.asr_router import inspect_wav
from interview_data_factory.common import ensure_local_path, sha256_file
from interview_data_factory.context_guard import VERSION as GUARD_VERSION
from interview_data_factory.local_whisper import (
    DEFAULT_MODEL_DIR, PRECISIONS, DecodeSettings, has_speech, load_decoder, make_engine,
)
from scripts.asr_context_eval import AVAILABLE_ARMS, read_jsonl, stable_hash, write_json

REQUEST_FIELDS = {
    "context_id", "arm", "hotwords", "whisper_prompt", "profile_hash", "compiler_version",
    "catalog_version", "prompt_characters", "hotword_count", "reference_accessed", "context_hash",
}


def wire(row: dict) -> dict | None:
    context = validate_wire_context({
        "version": CONTEXT_VERSION, "profile_hash": row["profile_hash"], "hotwords": row["hotwords"],
        "whisper_prompt": row["whisper_prompt"], "language_policy": "auto",
    })
    if row["arm"] == "baseline":
        if context["hotwords"]:
            raise ValueError("Baseline cannot contain hints")
        return None
    return context


def load_jobs(prepared: Path, bound: Path) -> list[tuple[dict, dict, Path]]:
    """Only consume the request, integrity and audio files. Never read answers."""
    audit = json.loads((bound / "audio_audit.json").read_text(encoding="utf-8"))
    if (sha256_file(bound / "audio_manifest.jsonl") != audit["audio_manifest_sha256"]
            or sha256_file(prepared / "protocol.json") != audit["prepared_protocol_sha256"]):
        raise ValueError("Audio manifest or frozen protocol changed")
    protocol = json.loads((prepared / "protocol.json").read_text(encoding="utf-8"))
    arms = protocol["arms"]
    if ("baseline" not in arms or len(arms) != len(set(arms)) or not set(arms) <= set(AVAILABLE_ARMS)
            or protocol["holdout_accessed"] is not False or protocol["context_built_from_answers"] is not False):
        raise ValueError("Expected isolated synthetic development protocol")
    contexts = read_jsonl(prepared / "context_arms.jsonl")
    if stable_hash(contexts) != protocol["context_rows_sha256"]:
        raise ValueError("Frozen contexts changed")
    approved = {}
    for row in contexts:
        if (set(row) != REQUEST_FIELDS or row["reference_accessed"] is not False
                or row["context_hash"] != stable_hash({k: v for k, v in row.items() if k != "context_hash"})
                or row["context_hash"] in approved):
            raise ValueError("Invalid context definition")
        wire(row)
        approved[row["context_hash"]] = row

    clips = {}
    for entry in read_jsonl(bound / "audio_manifest.jsonl"):
        case = entry["case_id"]
        if (entry["split"] != "synthetic_dev" or entry["reference_case_id"] != case
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", case) or case in clips
                or entry["path"] != f"audio/{case}.wav"):
            raise ValueError("Expected unique synthetic audio bindings")
        path = ensure_local_path(bound, entry["path"])
        info = inspect_wav(path)
        if (info["audio_sha256"] != entry["audio_sha256"]
                or not math.isclose(info["duration_s"], entry["duration_s"], abs_tol=1e-5)):
            raise ValueError("Audio bytes or duration changed")
        clips[case] = entry, path
    jobs, seen, sources = [], set(), {}
    for request in read_jsonl(prepared / "inference.jsonl"):
        case, arm = request["case_id"], request["arm"]
        definition = {k: v for k, v in request.items() if k != "case_id"}
        if (definition != approved.get(request["context_hash"]) or case not in clips or arm not in arms
                or (case, arm) in seen or sources.setdefault(case, request["context_id"]) != request["context_id"]):
            raise ValueError("Unknown, contaminated, duplicated or mismatched request")
        seen.add((case, arm))
        jobs.append((request, *clips[case]))
    if len(clips) != protocol["cases"] or not clips or len(jobs) != len(clips) * len(arms):
        raise ValueError("Incomplete paired request set")
    return jobs


def run_job(job: tuple[dict, dict, Path], engine, *, policy: str, settings_hash: str) -> dict:
    request, audio, path = job
    decoder = engine.decoder
    counts = {"encoder_calls": 0, "encoder_reuses": 0, "feature_reuses": 0, "language_reuses": 0}
    started = time.perf_counter()
    try:
        if policy == "guarded":
            result = engine.transcribe(audio_path=path, segment_id=request["case_id"], context=wire(request))
            status, text = result["status"], result["text"]
            decision = result["context_decision"]
            counts.update({key: result[key] for key in counts if key in result})
        elif policy == "direct":
            info = inspect_wav(path)
            if info["rms"] == 0 or (decoder.settings.speech_gate and not has_speech(path)):
                status, text, decision = "silence", "", "silence_gate"
            else:
                with decoder.encoder.scope() as stats:
                    text = decoder.decode(path, prompt=request["whisper_prompt"])["text"]
                    counts = stats.counts()
                status, decision = ("ok", "single_decode") if text else ("failed", "empty")
        else:
            raise AssertionError("Unexpected policy")
    except (OSError, RuntimeError, ValueError) as exc:
        status, text, decision = "failed", "", type(exc).__name__
    elapsed = time.perf_counter() - started
    if sha256_file(path) != audio["audio_sha256"]:
        raise ValueError("Input audio was modified during inference")
    return {"case_id": request["case_id"], "arm": request["arm"], "model_id": decoder.model_id,
            "model_revision": decoder.revision, "audio_sha256": audio["audio_sha256"],
            "context_hash": request["context_hash"], "decoding_hash": settings_hash,
            "status": status, "text": text, "decision": decision, "latency_s": elapsed, **counts}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", required=True, type=Path)
    parser.add_argument("--bound", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model-dir", type=Path, default=os.environ.get("RETEST_WHISPER_MODEL_DIR") or DEFAULT_MODEL_DIR)
    parser.add_argument("--device", choices=PRECISIONS, default="cpu")
    parser.add_argument("--precision")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--cpu-threads", type=int, default=4, help="CPU threads per decoder")
    parser.add_argument("--policy", choices=("direct", "guarded"), default="guarded")
    parser.add_argument("--no-speech-gate", action="store_true")
    parser.add_argument("--reuse-encoder", action="store_true", help="Reuse byte-identical Mel windows per request")
    parser.add_argument("--reuse-frontend", action="store_true", help="Also reuse default features and language detection")
    parser.add_argument("--seed", type=int, default=20261209)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output directory for each run")
    jobs = load_jobs(args.prepared, args.bound)
    settings = DecodeSettings(args.device, args.precision or PRECISIONS[args.device][0],
                              args.beam_size, not args.no_speech_gate, args.reuse_encoder or args.reuse_frontend,
                              args.reuse_frontend, cpu_threads=args.cpu_threads)
    decoder = load_decoder(args.model_dir, settings)
    engine = make_engine(args.bound, decoder)
    config = {**settings.describe(), "language": "auto", "policy": args.policy,
              "guard": GUARD_VERSION if args.policy == "guarded" else None,
              "packages": {key: version(key) for key in ("faster-whisper", "ctranslate2", "onnxruntime")}}
    settings_hash = stable_hash(config)
    # Exclude a single cold start. Shuffle the paired jobs to spread timing drift across arms.
    first = next(job for job in jobs if job[0]["arm"] == "baseline" and job[1]["audio_source"] != "known_no_speech")
    warmup = run_job(first, engine, policy=args.policy, settings_hash=settings_hash)
    if warmup["status"] == "failed":
        raise RuntimeError(f"Warm-up failed before the timed run: {warmup['decision']}")
    random.Random(args.seed).shuffle(jobs)
    args.output.mkdir(parents=True, exist_ok=False)
    counts, decisions, encoder = Counter(), Counter(), Counter()
    with (args.output / "predictions.jsonl").open("x", encoding="utf-8") as output:
        for job in jobs:
            result = run_job(job, engine, policy=args.policy, settings_hash=settings_hash)
            counts[result["status"]] += 1
            decisions[result["decision"]] += 1
            encoder.update({key: result[key] for key in ("encoder_calls", "encoder_reuses",
                                                          "feature_reuses", "language_reuses")})
            output.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
            output.flush()
    report = {"config": config, "decoding_hash": settings_hash, "model_revision": decoder.revision,
              "seed": args.seed, "warmup_s": warmup["latency_s"], "rows": len(jobs),
              "statuses": counts, "decisions": decisions, **encoder, "reference_accessed": False}
    write_json(args.output / "run.json", report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
