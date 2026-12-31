"""Check that a faster synthetic run preserves every paired ASR result.

Compares local run directories, emitting only counts and timing aggregates.
No model, reference answers, WAVs or network access are required.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.asr_context_eval import AVAILABLE_ARMS, read_jsonl, stable_hash

REUSE = ("reuse_encoder", "reuse_frontend")
KEYS = ("model_id", "model_revision", "audio_sha256", "context_hash")
OUTCOME = ("text", "status", "decision")
COUNTERS = ("encoder_calls", "encoder_reuses", "feature_reuses", "language_reuses")


def _read(folder: Path):
    report = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    config = report["config"]
    if (report.get("reference_accessed") is not False or not isinstance(config, dict)
            or report["decoding_hash"] != stable_hash(config)
            or any(type(config.get(key, False)) is not bool for key in REUSE)):
        raise ValueError("Invalid evaluation metadata")
    results = {}
    statuses, decisions = Counter(), Counter()
    for row in read_jsonl(folder / "predictions.jsonl"):
        key = row["case_id"], row["arm"]
        if key in results or key[1] not in AVAILABLE_ARMS:
            raise ValueError("Duplicate case or unknown arm")
        if (row.get("model_revision") != report.get("model_revision")
                or row.get("decoding_hash") != report["decoding_hash"]
                or not all(isinstance(row.get(k), str) and row[k] for k in KEYS)
                or not all(re.fullmatch(r"[a-f0-9]{64}", row[k]) for k in ("audio_sha256", "context_hash"))):
            raise ValueError("Run contains mismatched input or model metadata")
        duration = row["latency_s"]
        if type(duration) not in (float, int) or not math.isfinite(duration) or duration < 0:
            raise ValueError("Expected a finite nonnegative latency for each request")
        if (row["status"] not in {"ok", "failed", "silence"} or not isinstance(row["text"], str)
                or bool(row["text"].strip()) != (row["status"] == "ok") or not isinstance(row["decision"], str)):
            raise ValueError("Inconsistent prediction status")
        for counter in COUNTERS:
            if counter in row and (type(row[counter]) is not int or row[counter] < 0):
                raise ValueError("Invalid instrumentation count")
        statuses[row["status"]] += 1
        decisions[row["decision"]] += 1
        results[key] = row
    arms = {arm for _, arm in results}
    cases = {case for case, _ in results}
    if (not results or len(results) != report["rows"] or len(cases) * len(arms) != len(results)
            or "baseline" not in arms or statuses != report["statuses"] or decisions != report["decisions"]):
        raise ValueError("Incomplete paired predictions or inconsistent run totals")
    for counter in COUNTERS:
        if counter in report and (not all(counter in row for row in results.values())
                or sum(row[counter] for row in results.values()) != report[counter]):
            raise ValueError("Inconsistent instrumentation totals")
    return report, results


def _times(rows: list[dict]) -> dict:
    times = sorted(row["latency_s"] for row in rows)
    return {"samples": len(rows), "p50_s": statistics.median(times),
            "p95_s": times[math.ceil(len(times) * .95) - 1], "total_s": math.fsum(times),
            **{key: sum(row[key] for row in rows) if all(key in row for row in rows) else None for key in COUNTERS}}


def compare(before: Path, after: Path, *, vary_cpu_threads: bool = False,
            vary_audio_frontend: bool = False) -> dict:
    if vary_cpu_threads and vary_audio_frontend:
        raise ValueError("Vary only one factor at a time")
    base, left = _read(before)
    trial, right = _read(after)
    configs = [dict(r["config"]) for r in (base, trial)]
    # Runs before audio_frontend used scalar RMS and whole-clip VAD.
    frontends = [config.pop("audio_frontend", "reference") for config in configs]
    for frontend, config in zip(frontends, configs):
        if frontend not in ("reference", "vectorized", "prefix"):
            raise ValueError("Invalid audio frontend")
        if vary_audio_frontend:
            expected = "silero_prefix_v1" if frontend == "prefix" else "silero_whole_clip_v1"
            if config.get("speech_gate") is not True or config.pop("gate", None) != expected:
                raise ValueError("Inconsistent speech gate")
    if not vary_audio_frontend and frontends[0] != frontends[1]:
        raise ValueError("Use --vary-audio-frontend to compare audio frontends")
    # Older runs always used four threads. Keep the experiments independent.
    threads = [config.pop("cpu_threads", 4) for config in configs]
    if any(type(n) is not int or not 1 <= n <= 64 for n in threads):
        raise ValueError("Invalid CPU thread count")
    if vary_cpu_threads:
        if any(config.get("device") != "cpu" for config in configs):
            raise ValueError("CPU thread comparison requires CPU runs")
    else:
        if threads[0] != threads[1]:
            raise ValueError("Use --vary-cpu-threads to compare CPU thread counts")
        if not vary_audio_frontend:
            for config in configs:
                for key in REUSE:
                    config.pop(key, None)
    if configs[0] != configs[1] or base["seed"] != trial["seed"]:
        raise ValueError("Compare the same decoding options and shuffle seed")
    if left.keys() != right.keys():
        raise ValueError("Runs contain different requests")
    if any(left[key][field] != right[key][field] for key in left for field in KEYS):
        raise ValueError("Runs differ in audio, context or model")
    different = sum(any(left[k][f] != right[k][f] for f in OUTCOME) for k in left)
    failed = sum("failed" in (left[k]["status"], right[k]["status"]) for k in left)
    breakdown = {}
    for arm in sorted({arm for _, arm in left}):
        keys = [key for key in left if key[1] == arm]
        a, b = (_times([data[key] for key in keys]) for data in (left, right))
        breakdown[arm] = {"before": a, "after": b, "total_latency_reduction":
                          1 - b["total_s"] / a["total_s"] if a["total_s"] else None}
    return {"pairs": len(left), "different_outputs": different, "failed_pairs": failed,
            "outputs_match": different == 0 and failed == 0,
            "before_audio_frontend": frontends[0], "after_audio_frontend": frontends[1],
            "before_cpu_threads": threads[0], "after_cpu_threads": threads[1],
            "before_reuse": {k: base["config"].get(k, False) for k in REUSE},
            "after_reuse": {k: trial["config"].get(k, False) for k in REUSE}, "arms": breakdown}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    factor = parser.add_mutually_exclusive_group()
    factor.add_argument("--vary-cpu-threads", action="store_true",
                        help="Allow CPU thread counts to differ and require identical reuse options")
    factor.add_argument("--vary-audio-frontend", action="store_true",
                        help="Only vary PCM inspection and speech detection, keeping reuse fixed")
    opts = parser.parse_args()
    try:
        result = compare(opts.before, opts.after, vary_cpu_threads=opts.vary_cpu_threads,
                         vary_audio_frontend=opts.vary_audio_frontend)
    except (KeyError, ValueError, OSError, TypeError, OverflowError):
        parser.error("Invalid run, incomplete predictions or incompatible configurations")
    print(json.dumps(result, allow_nan=False, indent=2))
    raise SystemExit(0 if result["outputs_match"] else 1)
