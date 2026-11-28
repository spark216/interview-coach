from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .common import atomic_write_json, read_jsonl, relative_path, sha256_file, utc_now, write_jsonl
from .media import discover_videos, probe_media, recording_family_for_path, summarize_media

INVENTORY_NAME = "video_inventory_v1.jsonl"
INVENTORY_SUMMARY_NAME = "inventory_summary_v1.json"


def inventory_paths(root: Path) -> tuple[Path, Path]:
    directory = root / "manifests"
    return directory / INVENTORY_NAME, directory / INVENTORY_SUMMARY_NAME


def load_inventory(root: Path) -> list[dict[str, Any]]:
    path, _ = inventory_paths(root)
    if not path.is_file():
        raise FileNotFoundError(f"Inventory does not exist: {path}")
    return read_jsonl(path)


def build_inventory(root: Path, ffprobe: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    root = root.resolve()
    files = discover_videos(root)
    grouped: dict[str, list[Path]] = defaultdict(list)
    sizes: dict[str, int] = {}
    for path in files:
        digest = sha256_file(path)
        grouped[digest].append(path)
        sizes[digest] = path.stat().st_size

    records: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for digest, paths in sorted(grouped.items(), key=lambda item: item[0]):
        paths = sorted(paths, key=lambda item: item.as_posix())
        canonical = paths[0]
        record: dict[str, Any] = {
            "schema_version": 1,
            "video_id": f"video_{digest[:16]}",
            "source_sha256": digest,
            "source_path": relative_path(root, canonical),
            "recording_family": recording_family_for_path(canonical),
            "duplicate_paths": [relative_path(root, path) for path in paths[1:]],
            "source_file_count": len(paths),
            "size_bytes": sizes[digest],
            "created_at_utc": utc_now(),
        }
        try:
            record.update(summarize_media(probe_media(ffprobe, canonical)))
            record["status"] = "ok" if record["audio_streams"] else "error"
            if not record["audio_streams"]:
                record["error"] = "No audio stream found"
                errors.append({"source_path": record["source_path"], "error": record["error"]})
        except Exception as exc:
            record.update(
                {
                    "status": "error",
                    "error": str(exc),
                    "duration_s": None,
                    "video_streams": [],
                    "audio_streams": [],
                }
            )
            errors.append({"source_path": record["source_path"], "error": str(exc)})
        records.append(record)

    summary = {
        "schema_version": 1,
        "created_at_utc": utc_now(),
        "source_file_count": len(files),
        "unique_video_count": len(records),
        "recording_family_count": len({record["recording_family"] for record in records}),
        "duplicate_file_count": len(files) - len(records),
        "readable_video_count": sum(record["status"] == "ok" for record in records),
        "error_count": len(errors),
        "total_unique_bytes": sum(record["size_bytes"] for record in records),
        "total_unique_duration_s": sum(record["duration_s"] or 0 for record in records),
        "errors": errors,
    }
    return records, summary


def write_inventory(root: Path, records: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    inventory_path, summary_path = inventory_paths(root)
    write_jsonl(inventory_path, records)
    atomic_write_json(summary_path, summary)


def run_inventory(root: Path, ffprobe: str) -> dict[str, Any]:
    records, summary = build_inventory(root, ffprobe)
    write_inventory(root, records, summary)
    return summary
