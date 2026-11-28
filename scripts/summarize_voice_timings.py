"""Summarize browser playback measurements without mixing fixture, cold or warm runs."""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path


METRICS = ("answer_stop_to_playing", "answer_confirm_to_playing", "play_request_to_playing")


def summarize(warm: list[Path], cold: list[Path]) -> dict:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    seen: set[str] = set()
    for temperature, paths in (("warm", warm), ("cold", cold)):
        for path in paths:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            session = payload.get("session_id")
            mode = payload.get("mode")
            if (payload.get("schema") != "retest-voice-timing-v1" or not isinstance(session, str) or not session
                    or session in seen or mode not in {"fixture", "server-experiment"}):
                raise ValueError(f"Invalid or duplicate session: {path}")
            if type(payload.get("playback_started")) is not bool:
                raise ValueError(f"Playback status missing: {path}")
            for metric in METRICS:
                if metric not in payload.get("ms", {}):
                    raise ValueError(f"Metric {metric} is missing: {path}")
                value = payload["ms"][metric]
                if value is not None and (type(value) is not int or value < 0 or not payload["playback_started"]):
                    raise ValueError(f"Invalid {metric}: {path}")
            seen.add(session)
            groups[mode, temperature].append(payload)

    result = {}
    for (mode, temperature), entries in sorted(groups.items()):
        stats = {}
        for metric in METRICS:
            values = sorted(p["ms"][metric] for p in entries if p["ms"][metric] is not None)
            stats[metric] = {
                "n": len(values), "missing": len(entries) - len(values),
                "p50_ms": statistics.median(values) if values else None,
                "p95_ms": values[math.ceil(len(values) * 0.95) - 1] if values else None,
                "max_ms": values[-1] if values else None,
            }
        result[f"{mode}/{temperature}"] = {
            "sessions": len(entries), "routing": Counter(p.get("routing", "unknown") for p in entries),
            "playbacks_started": sum(p["playback_started"] for p in entries), "timing_ms": stats,
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("warm", nargs="*", type=Path)
    parser.add_argument("--cold", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not args.warm and not args.cold:
        parser.error("Pass at least one timing export")
    print(json.dumps(summarize(args.warm, args.cold), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
