"""Fit a small temporal CNN, calibrate using training data and freeze both graphs."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np
import onnx
import onnxruntime as ort
import torch
from onnxruntime.quantization import CalibrationDataReader, QuantFormat, QuantType, quantize_static
from onnxruntime.quantization.shape_inference import quant_pre_process
from torch import nn

from interview_data_factory.noise_features import BANDS, FRAMES
from scripts.noise_lab_examples import build, choose_threshold, counts


def network():
    layers = []
    channels = BANDS
    for width, kernel in ((48, 5), (48, 5), (64, 3)):
        layers.extend([nn.Conv1d(channels, width, kernel, stride=2, padding=kernel // 2, bias=False),
                       nn.BatchNorm1d(width), nn.ReLU()])
        channels = width
    return nn.Sequential(*layers, nn.AdaptiveAvgPool1d(1), nn.Flatten(), nn.Linear(channels, 1))


def fit(train, dev, device: str, seed: int):
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    model = network().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=.0025, weight_decay=.01)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=16)
    loss_fn = nn.BCEWithLogitsLoss()
    x, y = torch.from_numpy(train.x).to(device), torch.tensor(train.y, device=device, dtype=torch.float32)
    v, target = torch.from_numpy(dev.x).to(device), torch.tensor(dev.y, device=device, dtype=torch.float32)
    history, best, state, picked = [], float("inf"), None, None
    started = time.perf_counter()
    for epoch in range(1, 17):
        model.train()
        for batch in torch.randperm(len(x), device=device).split(64):
            opt.zero_grad(set_to_none=True)
            loss_fn(model(x[batch]).squeeze(1), y[batch]).backward()
            opt.step()
        schedule.step()
        model.eval()
        with torch.no_grad():
            loss = float(loss_fn(model(v).squeeze(1), target).item())
        history.append(round(loss, 7))
        if loss < best:
            state, picked, best = copy.deepcopy(model.state_dict()), epoch, loss
    if state is None or not np.isfinite(history).all():
        raise RuntimeError("Invalid training loss")
    model.load_state_dict(state)
    if device == "cuda":
        torch.cuda.synchronize()
    report = {"device": device, "seed": seed, "picked_epoch": picked, "dev_log_loss": history,
              "epochs": 16, "parameters": sum(p.numel() for p in model.parameters()),
              "fit_seconds": round(time.perf_counter() - started, 3),
              "torch_peak_bytes": torch.cuda.max_memory_allocated() if device == "cuda" else None}
    return model.cpu().eval(), report


class TrainReader(CalibrationDataReader):
    def __init__(self, windows):
        self._batches = iter(np.split(windows, 24))

    def get_next(self):
        batch = next(self._batches, None)
        return None if batch is None else {"logmel": batch}


def export_graphs(out: Path, model, train, seed):
    fp, quant = out / "fp32.onnx", out / "int8.onnx"
    with tempfile.TemporaryDirectory(dir=out) as folder:
        raw = Path(folder) / "raw.onnx"
        torch.onnx.export(model, torch.zeros(1, BANDS, FRAMES), str(raw),
                          input_names=["logmel"], output_names=["logit"], opset_version=17,
                          dynamic_axes={"logmel": {0: "n"}, "logit": {0: "n"}}, dynamo=False)
        quant_pre_process(input_model=raw, output_model_path=fp)
    onnx.checker.check_model(str(fp))
    indices = np.random.default_rng(seed).choice(len(train.x), 384, replace=False)
    quantize_static(str(fp), str(quant), TrainReader(train.x[indices]),
                    quant_format=QuantFormat.QDQ, per_channel=True, activation_type=QuantType.QInt8,
                    weight_type=QuantType.QInt8, op_types_to_quantize=["Conv", "Gemm", "MatMul"])
    onnx.checker.check_model(str(quant))
    graph = onnx.load(str(quant)).graph
    if not any(node.op_type == "QuantizeLinear" for node in graph.node):
        raise RuntimeError("The quantized model has no QDQ operators")
    return fp, quant


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cuda")
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--transients", action="store_true", help="Replace 25 percent of training noise draws")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output directory")
    if args.device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA is unavailable. Select --device cpu or check the PyTorch installation.")
    seen = set()
    train = build(args.input, "train", seen, transients=args.transients)["matched"]
    dev = build(args.input, "dev", seen)["matched"]
    model, fit_report = fit(train, dev, args.device, args.seed)
    print(json.dumps(fit_report), flush=True)
    args.output.mkdir(parents=True, exist_ok=False)
    fp, quant = export_graphs(args.output, model, train, args.seed)
    with torch.no_grad():
        reference = model(torch.from_numpy(dev.x)).numpy().reshape(-1)
    threshold = choose_threshold(reference, dev.y)
    energy_threshold = choose_threshold(dev.energy, dev.y)
    checked = {}
    for path in (fp, quant):
        session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        scores = session.run(["logit"], {"logmel": dev.x})[0].reshape(-1)
        if path == fp and not np.allclose(scores, reference, rtol=1e-4, atol=1e-4):
            raise RuntimeError("FP32 graph disagrees with the PyTorch model")
        checked[path.name] = {"sha256": file_hash(path), "bytes": path.stat().st_size,
                              "max_logit_change": float(np.max(abs(reference - scores))),
                              "decisions_changed": int(np.count_nonzero(
                                  (scores.astype(float) >= threshold) != (reference.astype(float) >= threshold))),
                              "dev": counts(scores, dev.y, threshold)}
    report = {"protocol": "synthetic-noise-v1", "train_windows": len(train.x), "dev_windows": len(dev.x),
              "training_noise": "transients" if args.transients else "original",
              "training": fit_report, "threshold": threshold, "energy_threshold": energy_threshold,
              "calibration_train_windows": 384, "dev_energy": counts(dev.energy, dev.y, energy_threshold),
              "graphs": checked, "versions": {"torch": torch.__version__, "numpy": np.__version__,
                                              "onnx": onnx.__version__, "ort": ort.__version__}}
    print(json.dumps(report), flush=True)
    # Keep fingerprints private. The evaluator checks for reuse of any train/dev PCM.
    with (args.output / "fit.json").open("x", encoding="utf-8") as handle:
        json.dump({**report, "fit_pcm_sha256": sorted(seen)}, handle, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
