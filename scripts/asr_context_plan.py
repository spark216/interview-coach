"""Export an offline, evidence-grounded bilingual ASR terminology plan.

This command never connects to a service or loads an ASR/LLM model. The JSON
contains matched-term evidence and input hashes, so treat an export containing
personal or proprietary terminology as local project data. Contact-pattern
checks do not provide general PII removal; review explicitly confirmed terms.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from interview_data_factory.asr_context import build_context
from interview_data_factory.asr_context_transport import (
    CONTEXT_VERSION,
    context_wire_hash,
    effective_context_hash,
    validate_wire_context,
)


def read_text(path: Path, max_bytes: int) -> str:
    if path.stat().st_size > max_bytes:
        raise ValueError("Input file exceeds the offline planner size limit")
    return path.read_text(encoding="utf-8-sig")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume-file", type=Path, required=True, help="Local UTF-8 resume/project text; not sent to a service")
    parser.add_argument("--question-file", type=Path, help="Optional local UTF-8 interview question")
    parser.add_argument("--confirmed-terms", type=Path, help="Optional UTF-8 JSON array of explicitly approved terms")
    parser.add_argument("--language-policy", choices=("auto", "en", "zh"), default="auto")
    parser.add_argument("--max-terms", type=int, default=32)
    parser.add_argument("--max-chars", type=int, default=384)
    parser.add_argument("--max-prompt-tokens", type=int, default=192,
                        help="Conservative UTF-8 byte budget, not a measured tokenizer count")
    parser.add_argument("--output", type=Path, required=True, help="New JSON path; existing output is never overwritten")
    args = parser.parse_args()
    try:
        if args.output.exists():
            raise FileExistsError("Output already exists; choose a new path")
        resume = read_text(args.resume_file, 120000)
        question = read_text(args.question_file, 32000) if args.question_file else ""
        confirmed = json.loads(read_text(args.confirmed_terms, 20000)) if args.confirmed_terms else []
        if not isinstance(confirmed, list) or any(not isinstance(term, str) for term in confirmed):
            raise ValueError("Confirmed terms must be a JSON array of strings")
        profile = build_context(resume, question, confirmed_terms=confirmed, max_terms=args.max_terms,
                                max_chars=args.max_chars, max_prompt_tokens=args.max_prompt_tokens)
        wire = validate_wire_context({"version": CONTEXT_VERSION, "profile_hash": profile["profile_hash"],
                                      "hotwords": profile["hotwords"], "whisper_prompt": profile["whisper_prompt"],
                                      "language_policy": args.language_policy})
        hashes = {"profile_hash": profile["profile_hash"], "context_wire_hash": context_wire_hash(wire),
                  "context_effective_hash": effective_context_hash(wire)}
        document = {
            "plan_version": "offline_asr_context_plan_v1", "mode": "offline_no_model",
            "created_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "hash_meanings": {
                "profile_hash": "Provenance/profile hash including source hashes, evidence and compiler settings",
                "context_wire_hash": "Exact canonical transport header hash including the provenance hash",
                "context_effective_hash": "Decoder context hash of version, hotwords, prompt and language; excludes provenance hash",
            },
            **hashes, "profile": profile, "wire_context": wire,
            "review_notes": [
                "Related terms are proposals and remain outside ASR hints unless explicitly confirmed.",
                "This export is a terminology plan, not a transcript or model-quality result.",
                "Original resume sentences are omitted, but matched-term evidence and source hashes remain.",
                "Unknown confirmed names are not automatically de-identified; review before sharing.",
            ],
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{type(exc).__name__}: {exc}\n")
    print(json.dumps({"mode": "offline_no_model", "output": str(args.output.resolve()),
                      "compiler_version": profile["version"], "catalog_version": profile["catalog_version"],
                      "grounded_concepts": len(profile["entries"]), "selected_terms": len(profile["hotwords"]),
                      "related_suggestions": len(profile["suggestions"]), "rejected_items": len(profile["rejected"]),
                      **hashes}, ensure_ascii=False))


if __name__ == "__main__":
    main()
