from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from .common import ensure_local_path, read_jsonl, utc_now, write_jsonl
from .evaluation import evaluate_predictions

DEFAULT_MODEL = "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"


def _weights_identity(model: Any) -> str:
    model_path = Path(str(getattr(model, "model_path", "") or ""))
    weights = model_path / "model.pt"
    if weights.is_file():
        digest = hashlib.sha256()
        with weights.open("rb") as handle:
            while chunk := handle.read(8 * 1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
    return "unknown-weight-hash"


def _hotwords(root: Path, weight: float) -> str:
    if weight <= 0:
        return ""
    document = json.loads((root.parent / "terms" / "core_cs_ai_v1.json").read_text(encoding="utf-8"))
    values: list[str] = []
    for term in document["terms"]:
        for alias in term.get("aliases", [term["canonical"]]):
            if " " not in alias:
                values.append(f"{alias} {weight}")
    return " ".join(values)


def run_funasr_baseline(
    root: Path,
    manifest_path: str | Path,
    output_directory: str | Path,
    model_id: str = DEFAULT_MODEL,
    split: str = "dev",
    allow_model_download: bool = False,
    hotword_weight: float = 0.0,
) -> dict[str, Any]:
    root = root.resolve()
    manifest = [
        record
        for record in read_jsonl(ensure_local_path(root, manifest_path))
        if split in {"dev", "test", "all"} and (split == "all" or record["split"] == split)
    ]
    if not manifest:
        raise ValueError(f"No records selected for split={split}")
    output = ensure_local_path(root, output_directory)
    output.mkdir(parents=True, exist_ok=True)
    selected_manifest = output / "eval_manifest.jsonl"
    write_jsonl(selected_manifest, manifest)
    prediction_path = output / "predictions.jsonl"
    completed = {record["segment_id"] for record in read_jsonl(prediction_path)} if prediction_path.is_file() else set()
    os.environ.setdefault("MODELSCOPE_CACHE", str(root.parent / "models" / "modelscope"))
    os.environ.setdefault("HF_HOME", str(root.parent / "models" / "huggingface"))
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if allow_model_download:
        os.environ.pop("MODELSCOPE_OFFLINE", None)
        os.environ.pop("HF_HUB_OFFLINE", None)
    else:
        os.environ["MODELSCOPE_OFFLINE"] = "1"
        os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from funasr import AutoModel

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available in the selected environment")
    visible = os.environ.get("CUDA_VISIBLE_DEVICES", "not-set")
    model = AutoModel(
        model=model_id,
        hub="ms",
        device="cuda:0",
        disable_update=True,
        trust_remote_code=False,
    )
    revision = _weights_identity(model)
    hotword = _hotwords(root, hotword_weight)
    environment = {
        "model_id": model_id,
        "weights_sha256": revision,
        "model_path": str(getattr(model, "model_path", "") or ""),
        "torch": torch.__version__,
        "funasr": __import__("funasr").__version__,
        "cuda_visible_devices": visible,
        "gpu_name": torch.cuda.get_device_name(0),
        "split": split,
        "hotword_weight": hotword_weight,
        "model_download_allowed": allow_model_download,
    }
    (output / "environment.json").write_text(json.dumps(environment, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with prediction_path.open("a", encoding="utf-8", newline="\n") as handle:
        for index, reference in enumerate(manifest, start=1):
            segment_id = reference["segment_id"]
            if segment_id in completed:
                continue
            audio = ensure_local_path(root, reference["clip_path"])
            started = time.perf_counter()
            kwargs: dict[str, Any] = {"input": str(audio), "batch_size": 1}
            if hotword:
                kwargs["hotword"] = hotword
            result = model.generate(**kwargs)
            latency = time.perf_counter() - started
            text = result[0].get("text", "") if result else ""
            if "sensevoice" in model_id.lower():
                from funasr.utils.postprocess_utils import rich_transcription_postprocess

                text = rich_transcription_postprocess(text)
            record = {
                "segment_id": segment_id,
                "text": text,
                "model_id": model_id,
                "model_revision": revision,
                "latency_s": latency,
                "hotword_weight": hotword_weight,
                "created_at_utc": utc_now(),
            }
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            if index % 8 == 0 or index == len(manifest):
                print(f"funasr baseline progress {index}/{len(manifest)}", flush=True)
    result = evaluate_predictions(root, selected_manifest, prediction_path, output)
    result["environment"] = environment
    return result
