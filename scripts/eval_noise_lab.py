"""Score frozen local graphs on new voices. Only aggregate counters leave memory."""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
import onnxruntime as ort

from interview_data_factory.noise_features import features
from interview_data_factory.noise_runtime import frozen
from scripts.noise_lab_examples import build, counts


def score(sessions, examples, threshold, energy_threshold):
    results = {}
    for name, data in examples.items():
        scores = {mode: session.run(["logit"], {"logmel": data.x})[0].reshape(-1).astype(float)
                  for mode, session in sessions.items()}
        reference = scores["fp32"]
        candidate = scores["int8"]
        stats = {mode: counts(value, data.y, threshold) for mode, value in scores.items()}
        stats["energy"] = counts(data.energy, data.y, energy_threshold)
        stats.update(source_clips=len(np.unique(data.source)),
                     decisions_changed=int(((reference >= threshold) != (candidate >= threshold)).sum()),
                     max_logit_change=float(np.max(np.abs(reference - candidate))))
        results[name] = stats
    return results


def timings(sessions, data, rounds=6, per_round=160):
    """Interleave single-threaded providers on the exact same input order."""
    histories = {key: {"graph": [], "with_frontend": []} for key in sessions}
    rng = np.random.default_rng(407)
    for session in sessions.values():
        for item in data.x[:32]:
            session.run(["logit"], {"logmel": item[None]})
    for turn in range(rounds):
        order = rng.integers(len(data.x), size=per_round)
        for key in (("fp32", "int8") if turn % 2 == 0 else ("int8", "fp32")):
            run = sessions[key].run
            for i in order:
                start = time.perf_counter_ns()
                x = features(data.waves[i])[None]
                ready = time.perf_counter_ns()
                run(["logit"], {"logmel": x})
                end = time.perf_counter_ns()
                histories[key]["graph"].append((end - ready) / 1000)
                histories[key]["with_frontend"].append((end - start) / 1000)

    def quantiles(values):
        return {f"p{p}": round(sorted(values)[math.ceil(len(values) * p / 100) - 1], 2)
                for p in (50, 95)}

    return {"unit": "microseconds", "calls_per_graph": rounds * per_round,
            **{key: {stage: quantiles(values) for stage, values in parts.items()}
               for key, parts in histories.items()}}


def evaluate(source: Path, models: Path, split: str = "eval") -> dict:
    if split not in ("eval", "verify"):
        raise ValueError("Only the synthetic evaluation partitions can be scored")
    report, sessions = frozen(models)
    seen = set(report["fit_pcm_sha256"])
    if split == "verify":
        from scripts.noise_lab_data import read_source
        read_source(source, "eval", seen)
    examples = build(source, split, seen)
    return {"protocol": report["protocol"], "seed": report["training"]["seed"],
            "split": split, "training_noise": report.get("training_noise", "original"),
            "versions": {"numpy": np.__version__, "ort": ort.__version__},
            "results": score(sessions, examples, report["threshold"], report["energy_threshold"]),
            "latency": timings(sessions, examples["matched"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True, help="New local output of train_noise_lab.py")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=("eval", "verify"), default="eval")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new report path")
    results = evaluate(args.input, args.models, args.split)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(results, handle, indent=2, allow_nan=False)
    print(json.dumps(results, allow_nan=False))
