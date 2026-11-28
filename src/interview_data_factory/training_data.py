from __future__ import annotations

import json
import wave
from collections import Counter
from pathlib import Path
from typing import Any

from .common import atomic_write_json, ensure_local_path, read_jsonl, relative_path, utc_now, write_jsonl
from .review_sample import select_video_segments


def _slice_wav(source: Path, destination: Path, start_ms: int, end_ms: int) -> int:
    with wave.open(str(source), "rb") as reader:
        sample_rate = reader.getframerate()
        if (sample_rate, reader.getnchannels(), reader.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"Expected 16 kHz mono PCM16: {source}")
        start_frame = round(start_ms * sample_rate / 1000)
        end_frame = round(end_ms * sample_rate / 1000)
        reader.setpos(start_frame)
        frames = reader.readframes(end_frame - start_frame)
        params = reader.getparams()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(destination), "wb") as writer:
        writer.setparams(params)
        writer.writeframes(frames)
    return len(frames) // 2


def create_training_data(root: Path) -> dict[str, Any]:
    root = root.resolve()
    clip_directory = root / "derived" / "train_clips_v1"
    list_directory = root / "list"
    if clip_directory.exists() or list_directory.exists():
        raise FileExistsError("Training clips and list already exist; refusing to overwrite them")
    candidates = read_jsonl(root / "manifests" / "train_dev_srt_segments_v1.jsonl")
    records: list[dict[str, Any]] = []
    for candidate in candidates:
        if candidate["split"] not in {"train", "dev"} or not candidate["training_candidate"]:
            continue
        source = ensure_local_path(root, candidate["audio_path"])
        clip = clip_directory / f"{candidate['segment_id']}.wav"
        samples = _slice_wav(source, clip, candidate["start_ms"], candidate["end_ms"])
        if samples <= 0 or not candidate["text"].strip():
            continue
        source_len = int(samples / 160)
        if source_len <= 0:
            continue
        target = candidate["text"].strip()
        records.append(
            {
                "key": candidate["segment_id"],
                "source": f"data/{relative_path(root, clip)}",
                "source_len": source_len,
                "target": target,
                "target_len": len(target.split()) if any(character.isspace() for character in target) else len(target),
                "split": candidate["split"],
                "video_id": candidate["video_id"],
                "label_quality": "silver_srt_unverified",
            }
        )
    write_jsonl(list_directory / "train.jsonl", [record for record in records if record["split"] == "train"])
    write_jsonl(list_directory / "val.jsonl", [record for record in records if record["split"] == "dev"])
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(record["video_id"], []).append({**record, "segment_id": record["key"], "start_ms": 0, "end_ms": record["source_len"] * 10})
    smoke: list[dict[str, Any]] = []
    for video_id in sorted(grouped):
        smoke.extend(record for record, _ in select_video_segments(grouped[video_id], 2, seed="train-smoke-v1")
        )
    write_jsonl(list_directory / "smoke_train.jsonl", [record for record in smoke if record["split"] == "train"])
    write_jsonl(list_directory / "smoke_val.jsonl", [record for record in smoke if record["split"] == "dev"])
    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "record_count": len(records),
        "split_counts": dict(Counter(record["split"] for record in records)),
        "smoke_counts": dict(Counter(record["split"] for record in smoke)),
        "duration_s": sum(record["source_len"] / 100 for record in records),
        "label_quality": "silver_srt_unverified",
        "contains_test": False,
    }
    atomic_write_json(root / "manifests" / "training_data_summary_v1.json", summary)
    return summary
