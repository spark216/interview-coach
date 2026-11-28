from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .common import ensure_local_path, read_jsonl, utc_now
from .evaluation import evaluate_predictions


def _model_revision(model_root: Path, model_size: str) -> str:
    snapshot_root = model_root / f"models--Systran--faster-whisper-{model_size}" / "snapshots"
    if snapshot_root.is_dir():
        snapshots = sorted(path for path in snapshot_root.iterdir() if path.is_dir())
        if snapshots:
            return snapshots[-1].name
    return "unknown-local-revision"


def run_whisper_baseline(
    root: Path,
    manifest_path: str | Path,
    output_directory: str | Path,
    model_size: str = "base",
    allow_model_download: bool = False,
    beam_size: int = 5,
    language_mode: str = "auto",
) -> dict[str, Any]:
    if model_size not in {"tiny", "base", "small"}:
        raise ValueError("Initial local baseline supports tiny, base or small")
    if language_mode not in {"auto", "reference"}:
        raise ValueError("language_mode must be auto or reference")
    root = root.resolve()
    manifest = read_jsonl(ensure_local_path(root, manifest_path))
    output = ensure_local_path(root, output_directory)
    output.mkdir(parents=True, exist_ok=True)
    prediction_path = output / "predictions.jsonl"
    completed = {record["segment_id"] for record in read_jsonl(prediction_path)} if prediction_path.is_file() else set()
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    if allow_model_download:
        os.environ.pop("HF_HUB_OFFLINE", None)
    else:
        os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel

    model_root = root.parent / "models" / "asr"
    model_root.mkdir(parents=True, exist_ok=True)
    model = WhisperModel(
        model_size,
        device="cpu",
        compute_type="int8",
        download_root=str(model_root),
        local_files_only=not allow_model_download,
        cpu_threads=4,
        num_workers=1,
    )
    revision = _model_revision(model_root, model_size)
    model_id = f"Systran/faster-whisper-{model_size}"
    with prediction_path.open("a", encoding="utf-8", newline="\n") as handle:
        for index, reference in enumerate(manifest, start=1):
            segment_id = reference["segment_id"]
            if segment_id in completed:
                continue
            audio = ensure_local_path(root, reference["clip_path"])
            language = reference["language_guess"] if language_mode == "reference" and reference["language_guess"] in {"zh", "en"} else None
            started = time.perf_counter()
            segments, info = model.transcribe(
                str(audio),
                language=language,
                beam_size=beam_size,
                condition_on_previous_text=False,
                vad_filter=False,
            )
            text = "".join(segment.text for segment in segments).strip()
            latency = time.perf_counter() - started
            record = {
                "segment_id": segment_id,
                "text": text,
                "model_id": model_id,
                "model_revision": revision,
                "language_mode": language_mode,
                "detected_language": info.language,
                "language_probability": info.language_probability,
                "latency_s": latency,
                "created_at_utc": utc_now(),
            }
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            if index % 8 == 0 or index == len(manifest):
                print(f"baseline progress {index}/{len(manifest)}", flush=True)
    result = evaluate_predictions(root, manifest_path, prediction_path, output)
    result["model_download_allowed_for_this_run"] = allow_model_download
    result["language_mode"] = language_mode
    return result
