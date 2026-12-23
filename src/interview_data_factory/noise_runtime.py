"""Load only the synthetic experiment's locally generated ONNX graphs."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import onnxruntime as ort

from .noise_features import BANDS, FRAMES


def frozen(bundle: Path, kinds=("fp32", "int8")) -> tuple[dict, dict]:
    manifest = bundle / "fit.json"
    if manifest.stat().st_size > 256_000 or manifest.resolve() != manifest.absolute():
        raise ValueError("Invalid local experiment metadata")
    report = json.loads(manifest.read_text(encoding="utf-8"))
    seen = report["fit_pcm_sha256"]
    if (report["protocol"] != "synthetic-noise-v1" or len(seen) != 80 or len(set(seen)) != 80
            or not all(re.fullmatch("[a-f0-9]{64}", item) for item in seen)
            or not all(math.isfinite(report[key]) for key in ("threshold", "energy_threshold"))):
        raise ValueError("Expected a frozen synthetic noise experiment")
    sessions = {}
    for kind in kinds:
        if kind not in {"fp32", "int8"}:
            raise ValueError("Unknown local model precision")
        name = kind + ".onnx"
        path = bundle / name
        if path.stat().st_size > 2 * 1024 * 1024 or path.resolve() != path.absolute():
            raise ValueError("Unexpected graph size or path")
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != report["graphs"][name]["sha256"]:
            raise ValueError("Graph changed since training")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        session = ort.InferenceSession(blob, sess_options=opts, providers=["CPUExecutionProvider"])
        inputs = session.get_inputs()
        if len(inputs) != 1 or inputs[0].name != "logmel" or inputs[0].shape[1:] != [BANDS, FRAMES]:
            raise ValueError("Invalid model input contract")
        sessions[kind] = session
    return report, sessions
