"""Decide whether to change topics now, and defer supported findings until the end."""
from __future__ import annotations

from copy import deepcopy
from typing import Any


class TurnReviews:
    """One ordered interview. Call record under the session's existing submission lock.

    The caller handles consent, redaction and inference. This class performs no I/O
    and retains neither transcript. Positions start at one, including skipped turns.
    """

    def __init__(self, total: int):
        if type(total) is not int or total < 1:
            raise ValueError("Expected a positive turn count")
        self._total = total
        self._count = 0
        self._reviews: dict[int, dict[str, Any]] = {}

    def record(
        self,
        turn: int,
        *,
        original: str = "",
        screened: str = "",
        result: dict[str, Any] | None = None,
        stop: bool = False,
        failed: bool = False,
    ) -> bool:
        """Return True to rule out a follow-up. An unavailable review is not a pass."""
        if type(turn) is not int or turn != self._count + 1 or turn > self._total:
            raise ValueError("Unexpected turn")
        if type(stop) is not bool or type(failed) is not bool:
            raise ValueError("Invalid routing flags")
        self._count = turn
        if failed:
            return True
        if result is None:
            return stop
        if not isinstance(result, dict) or not all(
            isinstance(s, str) and s.strip() for s in (original, screened)
        ):
            return True

        verdict = result.get("verdict")
        issues = result.get("issues")
        if verdict not in ("clear", "check", "fact") or not isinstance(issues, list):
            return True
        if (verdict == "fact") != bool(issues):
            return True

        supported = []
        for item in issues:
            if not isinstance(item, dict) or not all(
                isinstance(item.get(k), str) and item[k].strip() for k in ("quote", "why", "fix")
            ):
                continue
            # Neither an invented quotation nor a redaction marker is evidence.
            if item["quote"] in original and item["quote"] in screened:
                supported.append({k: item[k] for k in ("quote", "why", "fix")})
        if verdict == "fact" and not supported:
            return True
        self._reviews[turn] = {"verdict": verdict, "issues": supported}
        return stop or verdict != "clear"

    def report(self) -> dict[int, dict[str, Any]]:
        """Return a snapshot for the final review, never an in-progress score."""
        if self._count != self._total:
            raise RuntimeError("Interview is still in progress")
        return deepcopy(self._reviews)
