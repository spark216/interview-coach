from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
EXCLUDED_DIRECTORIES = {"derived", "manifests", "annotations", "reports", "imports"}


def discover_videos(root: Path) -> list[Path]:
    root = root.resolve()
    discovered: list[Path] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if name not in EXCLUDED_DIRECTORIES and not name.startswith(".") and not (Path(directory) / name).is_symlink()
        )
        for filename in sorted(filenames):
            path = Path(directory) / filename
            if path.suffix.lower() in VIDEO_EXTENSIONS and path.is_file() and not path.is_symlink():
                discovered.append(path)
    return sorted(discovered, key=lambda item: item.as_posix())


def recording_family_for_path(value: str | Path) -> str:
    stem = Path(value).stem
    stem = re.sub(r"_apollotmp$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"\s*\(\d+\)$", "", stem)
    return stem.casefold()


def probe_media(ffprobe: str, path: Path, timeout_s: int = 300) -> dict[str, Any]:
    command = [
        ffprobe,
        "-protocol_whitelist",
        "file,pipe",
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_s)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path.name}: {result.stderr.strip()}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe returned invalid JSON for {path.name}") from exc


def _number(value: Any) -> float | int | None:
    if value in (None, "", "N/A"):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def summarize_media(raw: dict[str, Any]) -> dict[str, Any]:
    streams = raw.get("streams", [])
    video_streams = [
        {
            "stream_index": stream.get("index"),
            "codec": stream.get("codec_name"),
            "width": stream.get("width"),
            "height": stream.get("height"),
            "frame_rate": stream.get("r_frame_rate"),
            "bit_rate": _number(stream.get("bit_rate")),
        }
        for stream in streams
        if stream.get("codec_type") == "video"
    ]
    audio_streams = [
        {
            "stream_index": stream.get("index"),
            "codec": stream.get("codec_name"),
            "sample_rate": _number(stream.get("sample_rate")),
            "channels": stream.get("channels"),
            "channel_layout": stream.get("channel_layout"),
            "bit_rate": _number(stream.get("bit_rate")),
            "duration_s": _number(stream.get("duration")),
            "start_time_s": _number(stream.get("start_time")),
        }
        for stream in streams
        if stream.get("codec_type") == "audio"
    ]
    media_format = raw.get("format", {})
    return {
        "duration_s": _number(media_format.get("duration")),
        "format_name": media_format.get("format_name"),
        "container_bit_rate": _number(media_format.get("bit_rate")),
        "video_streams": video_streams,
        "audio_streams": audio_streams,
    }
