from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Any

from .common import atomic_write_json, utc_now
from .inventory import load_inventory
from .media import recording_family_for_path


def split_path(root: Path, frozen: bool = False) -> Path:
    return root / "manifests" / ("split_v1.json" if frozen else "split_draft_v1.json")


def automatic_counts(total: int) -> tuple[int, int, int]:
    if total < 3:
        raise ValueError("At least three unique videos are required for train/dev/test")
    dev = max(1, round(total * 0.15))
    test = max(1, round(total * 0.15))
    train = total - dev - test
    if train < 1:
        raise ValueError("Not enough videos for a non-empty training split")
    return train, dev, test


def make_split(
    root: Path,
    seed: str = "interview-data-v1",
    counts: tuple[int, int, int] | None = None,
    freeze: bool = False,
) -> dict[str, Any]:
    records = [record for record in load_inventory(root) if record.get("status") == "ok"]
    total = len(records)
    targets = counts or automatic_counts(total)
    if min(targets) < 1 or sum(targets) != total:
        raise ValueError(f"Split counts must be positive and sum to {total}")
    target_by_split = dict(zip(("train", "dev", "test"), targets))

    families: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        family = record.get("recording_family") or recording_family_for_path(record["source_path"])
        families[family].append(record)
    if len(families) < 3:
        raise ValueError("At least three recording families are required for leakage-safe splits")
    ordered_families = sorted(
        families,
        key=lambda family: hashlib.sha256(f"{seed}:{family}".encode("utf-8")).hexdigest(),
    )

    assigned: dict[str, list[dict[str, Any]]] = {"train": [], "dev": [], "test": []}
    for family in ordered_families:
        group = families[family]
        split_name = min(
            ("train", "dev", "test"),
            key=lambda name: ((len(assigned[name]) + len(group)) / target_by_split[name], ("train", "dev", "test").index(name)),
        )
        assigned[split_name].extend(group)

    members = [
        {
            "video_id": record["video_id"],
            "source_sha256": record["source_sha256"],
            "source_path": record["source_path"],
            "recording_family": record.get("recording_family") or recording_family_for_path(record["source_path"]),
            "split": split_name,
        }
        for split_name in ("train", "dev", "test")
        for record in assigned[split_name]
    ]
    result = {
        "schema_version": 2,
        "split_id": "split_v1",
        "status": "frozen" if freeze else "draft",
        "created_at_utc": utc_now(),
        "seed": seed,
        "selection_rule": "recording-family grouped sha256(seed + ':' + recording_family), balanced by target fill ratio",
        "requested_counts": target_by_split,
        "counts": {name: len(assigned[name]) for name in ("train", "dev", "test")},
        "recording_family_counts": {name: len({member["recording_family"] for member in members if member["split"] == name}) for name in ("train", "dev", "test")},
        "members": members,
    }
    destination = split_path(root, frozen=freeze)
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite an existing split: {destination}")
    atomic_write_json(destination, result)
    return result
