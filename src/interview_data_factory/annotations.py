from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from .common import read_jsonl, utc_now, write_jsonl

DECISIONS = {"keep", "edit", "drop", "unsure"}
SPEAKER_ROLES = {"unknown", "candidate", "interviewer", "other", "mixed"}
LANGUAGE_TYPES = {"unknown", "english_intro", "zh_tech", "code_switch", "other"}


class RevisionConflict(Exception):
    def __init__(self, current: dict[str, Any]):
        super().__init__("Annotation revision conflict")
        self.current = current


def validate_annotation(sample: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    decision = payload.get("decision")
    speaker_role = payload.get("speaker_role")
    language_type = payload.get("language_type")
    if decision not in DECISIONS:
        raise ValueError("Invalid decision")
    if speaker_role not in SPEAKER_ROLES:
        raise ValueError("Invalid speaker_role")
    if language_type not in LANGUAGE_TYPES:
        raise ValueError("Invalid language_type")
    start_ms = payload.get("start_ms")
    end_ms = payload.get("end_ms")
    if isinstance(start_ms, bool) or isinstance(end_ms, bool) or not isinstance(start_ms, int) or not isinstance(end_ms, int):
        raise ValueError("start_ms and end_ms must be integer milliseconds")
    if not (0 <= start_ms < end_ms):
        raise ValueError("Invalid segment boundaries")
    source_duration_ms = round(sample["source_wav_duration_s"] * 1000) + 100
    if end_ms > source_duration_ms:
        raise ValueError("Segment exceeds source WAV duration")
    if decision == "keep" and (start_ms != sample["start_ms"] or end_ms != sample["end_ms"]):
        raise ValueError("Use edit when changing segment boundaries")
    transcript = str(payload.get("transcript", "")).strip()
    notes = str(payload.get("notes", "")).strip()
    if len(transcript) > 20000 or len(notes) > 2000:
        raise ValueError("Text is too long")
    if decision in {"keep", "edit"} and not transcript:
        raise ValueError("Transcript is required for keep/edit")
    overlap = payload.get("overlap")
    if overlap not in (True, False, None):
        raise ValueError("overlap must be true, false or null")
    terms = payload.get("terms", [])
    if not isinstance(terms, list) or any(not isinstance(term, str) for term in terms):
        raise ValueError("terms must be a list of strings")
    terms = list(dict.fromkeys(term.strip() for term in terms if term.strip()))
    if len(terms) > 100 or any(len(term) > 100 for term in terms):
        raise ValueError("Too many or overly long terms")
    return {
        "decision": decision,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "speaker_role": speaker_role,
        "language_type": language_type,
        "transcript": transcript,
        "overlap": overlap,
        "terms": terms,
        "notes": notes,
    }


class AnnotationStore:
    def __init__(self, root: Path, namespace: str = "review_v1"):
        self.root = root.resolve()
        self.directory = self.root / "annotations" / namespace
        if namespace == "review_v1":
            self.directory = self.root / "annotations"
            self.history_path = self.directory / "review_history_v1.jsonl"
            self.latest_path = self.directory / "review_latest_v1.jsonl"
        else:
            self.history_path = self.directory / "history.jsonl"
            self.latest_path = self.directory / "latest.jsonl"
        self._lock = threading.Lock()
        self._latest: dict[str, dict[str, Any]] = {}
        if self.history_path.is_file():
            for record in read_jsonl(self.history_path):
                self._latest[record["segment_id"]] = record
        self._write_latest()

    def _write_latest(self) -> None:
        records = sorted(self._latest.values(), key=lambda item: item["segment_id"])
        write_jsonl(self.latest_path, records)

    def get(self, segment_id: str) -> dict[str, Any] | None:
        return self._latest.get(segment_id)

    def save(self, sample: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")
        annotation = validate_annotation(sample, payload)
        with self._lock:
            current = self._latest.get(sample["segment_id"])
            current_revision = current["revision"] if current else 0
            if expected_revision != current_revision:
                raise RevisionConflict(current or {"segment_id": sample["segment_id"], "revision": 0})
            record = {
                "schema_version": 1,
                "event_id": uuid4().hex,
                "segment_id": sample["segment_id"],
                "source_segment_hash": sample["source_segment_hash"],
                "revision": current_revision + 1,
                "previous_revision": current_revision,
                "updated_at_utc": utc_now(),
                "annotation": annotation,
            }
            self.directory.mkdir(parents=True, exist_ok=True)
            with self.history_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            self._latest[sample["segment_id"]] = record
            self._write_latest()
            return record

    def progress(self, sample_ids: list[str]) -> dict[str, Any]:
        decisions = {decision: 0 for decision in sorted(DECISIONS)}
        reviewed = 0
        for segment_id in sample_ids:
            record = self._latest.get(segment_id)
            if record:
                decisions[record["annotation"]["decision"]] += 1
                reviewed += 1
        return {"total": len(sample_ids), "reviewed": reviewed, "remaining": len(sample_ids) - reviewed, "decisions": decisions}
