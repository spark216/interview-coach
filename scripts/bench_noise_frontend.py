"""Compare two implementations of the same waveform frontend with frozen graphs."""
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

from interview_data_factory.noise_features import features, packed_features
from interview_data_factory.noise_runtime import frozen
from scripts.noise_lab_data import read_source
from scripts.noise_lab_examples import build


def check(examples, sessions, threshold):
    total = 0
    delta = 0.
    decisions = dict.fromkeys(sessions, 0)
    for group in examples.values():
        packed = np.stack([packed_features(y) for y in group.waves])
        total += len(packed)
        if not np.isfinite(packed).all():
            raise RuntimeError("Nonfinite feature")
        delta = max(delta, float(np.max(np.abs(packed - group.x))))
        for key, graph in sessions.items():
            def predict(values):
                scores = graph.run(["logit"], {"logmel": values})[0].astype(float)
                if not np.isfinite(scores).all():
                    raise RuntimeError("Nonfinite logit")
                return scores >= threshold
            decisions[key] += int(np.count_nonzero(predict(group.x) != predict(packed)))
    return {"windows": total, "max_feature_error": delta, "decision_changes": decisions}


def bench(session, waves):
    rng = np.random.default_rng(407)
    totals = {"reference": [], "packed": []}
    frontend = {"reference": features, "packed": packed_features}
    for fn in frontend.values():
        for wave in waves[:32]:
            session.run(["logit"], {"logmel": fn(wave)[None]})
    for turn in range(6):
        order = rng.integers(len(waves), size=160)
        for key in (("packed", "reference") if turn % 2 else ("reference", "packed")):
            fn = frontend[key]
            for index in order:
                selection = waves[index]
                start = time.perf_counter_ns()
                session.run(["logit"], {"logmel": fn(selection)[None]})
                totals[key].append((time.perf_counter_ns() - start) / 1000)
    return {key: {"samples": len(times), "mean": round(np.mean(times).item(), 2),
                  **{f"p{p}": round(sorted(times)[math.ceil(len(times) * p / 100) - 1], 2) for p in (50, 95)}}
            for key, times in totals.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new aggregate report path")
    fit, sessions = frozen(args.models)
    seen = set(fit["fit_pcm_sha256"])
    read_source(args.input, "eval", seen)
    examples = build(args.input, "verify", seen)
    result = {"protocol": fit["protocol"], "seed": fit["training"]["seed"],
              "versions": {"numpy": np.__version__, "ort": ort.__version__},
              "check": check(examples, sessions, fit["threshold"]),
              "int8_waveform_us": bench(sessions["int8"], examples["matched"].waves)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as fp:
        json.dump(result, fp, indent=2, allow_nan=False)
    print(json.dumps(result, allow_nan=False))
    if result["check"]["max_feature_error"] > 1e-4 or any(result["check"]["decision_changes"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
