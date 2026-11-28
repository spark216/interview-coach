from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .evaluation_helpers import normalize_for_terms


def evaluate_term_recall(rows: list[dict[str, Any]], terms_path: Path) -> dict[str, Any] | None:
    if not terms_path.is_file():
        return None
    document = json.loads(terms_path.read_text(encoding="utf-8"))
    total_reference = 0
    total_found = 0
    by_term: list[dict[str, Any]] = []
    for term in document["terms"]:
        canonical = term["canonical"]
        aliases = term.get("aliases", [canonical])
        reference_count = 0
        found_count = 0
        for row in rows:
            reference_text = normalize_for_terms(row["reference_text"])
            hypothesis_text = normalize_for_terms(row["hypothesis_text"])
            reference_occurrences = sum(_count_alias(reference_text, alias) for alias in aliases)
            if not reference_occurrences:
                continue
            hypothesis_occurrences = sum(_count_alias(hypothesis_text, alias) for alias in aliases)
            reference_count += reference_occurrences
            found_count += min(reference_occurrences, hypothesis_occurrences)
        if reference_count:
            by_term.append(
                {
                    "canonical": canonical,
                    "reference_occurrences": reference_count,
                    "matched_occurrences": found_count,
                    "recall": found_count / reference_count,
                }
            )
        total_reference += reference_count
        total_found += found_count
    return {
        "lexicon_version": document["version"],
        "reference_occurrences": total_reference,
        "matched_occurrences": total_found,
        "recall": total_found / max(1, total_reference),
        "by_term": by_term,
    }


def _count_alias(text: str, alias: str) -> int:
    normalized_alias = normalize_for_terms(alias)
    if not normalized_alias:
        return 0
    if normalized_alias.isascii():
        return len(re.findall(rf"(?<![a-z0-9]){re.escape(normalized_alias)}(?![a-z0-9])", text))
    return text.count(normalized_alias)
