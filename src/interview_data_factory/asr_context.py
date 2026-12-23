"""Compile bounded ASR hints from local resume/question evidence.

No model runs here. Optional LLM output is treated as untrusted proposals, never
as a source of facts or a transcription correction. Only a curated alias match
or an explicit user-confirmed technical term can enter the decoding hints.
The syntax/contact-pattern checks are not a general PII detector. A name can
still be explicitly confirmed as a term; review confirmations before export.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any


VERSION = "grounded_asr_context_v2"
LOCAL_CATALOG = Path(__file__).resolve().parents[2] / "terms" / "context_catalog_v1.json"
DEMO_CATALOG = Path(__file__).with_name("demo_catalog.json")
DEFAULT_CATALOG = LOCAL_CATALOG if LOCAL_CATALOG.is_file() else DEMO_CATALOG
_CONTACT = re.compile(r"@|https?\s*:|www\.|[/\\]|\d{7,}|\b\d{3}[- .]\d{3,4}[- .]\d{3,4}\b", re.I)
_INSTRUCTION = re.compile(r"ignore|instruction|system prompt|忽略|指令|密码|口令|身份证|电话|邮箱", re.I)
_TERM = re.compile(r"[\w\u3400-\u9fff][\w\u3400-\u9fff .+#-]{0,63}\Z", re.UNICODE)


def _normal(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def _key(value: str) -> str:
    return _normal(value).casefold()


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_term(value: Any) -> str | None:
    """Check hint syntax and obvious contact/instruction patterns, not all PII."""
    if not isinstance(value, str):
        return None
    term = _normal(value)
    if (not term or not _TERM.fullmatch(term) or _CONTACT.search(term)
            or _INSTRUCTION.search(term) or len(term.split()) > 8
            or sum("\u3400" <= ch <= "\u9fff" for ch in term) > 24):
        return None
    return term


def _alias_pattern(alias: str) -> re.Pattern[str]:
    # ASCII boundaries deliberately do not reject a Chinese character adjacent
    # to an acronym: "使用RAG检索" is valid, "storage" is not evidence for RAG.
    normalized_alias = _normal(alias)
    left = r"(?<![a-zA-Z0-9_])" if normalized_alias[0].isascii() else ""
    right = r"(?![a-zA-Z0-9_])" if normalized_alias[-1].isascii() else ""
    # Ordinary English "map" and "rag" are not evidence for technical acronyms.
    # A lowercase acronym can still be admitted by explicit user confirmation.
    flags = 0 if normalized_alias in {"mAP", "IoU", "RAG"} else re.IGNORECASE
    return re.compile(left + re.escape(normalized_alias) + right, flags)


def _alias_match(text: str, alias: str) -> re.Match[str] | None:
    return _alias_pattern(alias).search(text)


def _grounded_matches(source: str, catalog: dict[str, dict[str, Any]]) -> dict[str, tuple[int, int, dict[str, Any], str]]:
    observed = []
    for item in catalog.values():
        for alias in item["aliases"]:
            observed.extend((match.start(), match.end(), item, alias)
                            for match in _alias_pattern(alias).finditer(source))
    # Longest evidence wins at a shared span. A distinct occurrence elsewhere
    # still establishes its own concept, e.g. "LoRA 与量化低秩适配".
    longest: dict[str, tuple[int, int, dict[str, Any], str]] = {}
    farthest_end, farthest_start = -1, -1
    for start, end, item, alias in sorted(observed, key=lambda value: (value[0], -value[1])):
        if end < farthest_end or (end == farthest_end and start != farthest_start):
            continue
        if end > farthest_end:
            farthest_start, farthest_end = start, end
        longest.setdefault(_key(item["canonical"]), (start, end, item, alias))
    return longest


def _catalog(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    raw = path.read_text(encoding="utf-8-sig")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("version"), str) or not isinstance(data.get("terms"), list):
        raise ValueError("Invalid context catalog")
    by_canonical: dict[str, dict[str, Any]] = {}
    aliases: dict[str, str] = {}
    for item in data["terms"]:
        if not isinstance(item, dict) or not _safe_term(item.get("canonical")):
            raise ValueError("Invalid catalog term")
        canonical = _normal(item["canonical"])
        if _key(canonical) in by_canonical:
            raise ValueError("Duplicate catalog canonical")
        values = item.get("aliases", [canonical])
        if not isinstance(values, list) or not values or any(not _safe_term(v) for v in values):
            raise ValueError("Invalid catalog aliases")
        clean_aliases = list(dict.fromkeys([canonical, *map(_normal, values)]))
        related = item.get("related", [])
        if not isinstance(related, list) or any(not isinstance(v, str) for v in related):
            raise ValueError("Invalid catalog relations")
        by_canonical[_key(canonical)] = {"canonical": canonical, "aliases": clean_aliases, "related": related}
        for alias in clean_aliases:
            normalized = _key(alias)
            if normalized in aliases and aliases[normalized] != canonical:
                raise ValueError("Ambiguous catalog alias")
            aliases[normalized] = canonical
    if any(_key(r) not in by_canonical for item in by_canonical.values() for r in item["related"]):
        raise ValueError("Unknown related catalog term")
    return {"version": data["version"], "sha256": _sha(raw)}, by_canonical


def _bounded_items(items: Iterable[Any], limit: int, label: str) -> list[Any]:
    if isinstance(items, (str, bytes, dict)):
        raise ValueError(f"{label} must be a list-like collection")
    try:
        iterator = iter(items)
    except TypeError as exc:
        raise ValueError(f"{label} must be iterable") from exc
    result = []
    for item in iterator:
        if len(result) == limit:
            raise ValueError(f"Too many {label}")
        result.append(item)
    return result


def build_context(
    resume_text: str,
    question_text: str = "",
    confirmed_terms: Iterable[str] = (),
    llm_candidates: Iterable[dict[str, Any]] = (),
    *,
    catalog_path: Path | str | None = None,
    max_terms: int = 32,
    max_chars: int = 384,
    max_prompt_tokens: int = 192,
) -> dict[str, Any]:
    """Return JSON-serializable, reproducible hints; no input text is changed.

    LLM candidates use ``{term, source: resume|question, evidence, aliases?,
    parent?}``. ``evidence`` must occur verbatim in the named source and include
    a matching catalog alias. Unknown aliases and related terms stay suggestions
    until listed in ``confirmed_terms``. Matching a topic never proves a skill.

    ``max_prompt_tokens`` is a conservative UTF-8 byte budget for byte-based
    tokenizers, not a measured tokenizer token count. Separators count toward
    all length limits. No resume sentences are sent in ``whisper_prompt``.
    """
    if not isinstance(resume_text, str) or not isinstance(question_text, str):
        raise ValueError("Resume and question must be strings")
    if len(resume_text) > 30000 or len(question_text) > 8000:
        raise ValueError("Context source exceeds local limit")
    for label, value, ceiling in (("max_terms", max_terms, 256), ("max_chars", max_chars, 4096),
                                  ("max_prompt_tokens", max_prompt_tokens, 4096)):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= ceiling:
            raise ValueError(f"Invalid {label}")
    catalog_meta, catalog = _catalog(Path(catalog_path) if catalog_path is not None else DEFAULT_CATALOG)
    alias_index = {_key(alias): item for item in catalog.values() for alias in item["aliases"]}
    raw_sources = {"question": question_text, "resume": resume_text}
    sources = {name: _normal(value) for name, value in raw_sources.items()}
    entries: dict[str, dict[str, Any]] = {}
    suggestions: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    def activate(item: dict[str, Any], evidence: dict[str, Any], priority: int) -> None:
        canonical_key = _key(item["canonical"])
        if canonical_key not in entries:
            entries[canonical_key] = {"canonical": item["canonical"], "aliases": item["aliases"][:],
                                      "evidence": [], "priority": priority, "selected_aliases": []}
        entry = entries[canonical_key]
        entry["priority"] = min(entry["priority"], priority)
        if evidence not in entry["evidence"]:
            entry["evidence"].append(evidence)

    # Evidence comes only from local input sources; no predicted text, reference
    # answer, or inferred student claim participates in hint construction.
    for name, source in sources.items():
        for start, end, item, alias in _grounded_matches(source, catalog).values():
            activate(item, {"source": name, "quote": source[start:end],
                            "normalized_start": start, "normalized_end": end,
                            "kind": "direct_catalog_alias"}, 1 if name == "question" else 2)

    for value in _bounded_items(confirmed_terms, 64, "confirmed terms"):
        term = _safe_term(value)
        if term is None:
            rejected.append({"reason": "unsafe_confirmed_term"})
            continue
        item = alias_index.get(_key(term), {"canonical": term, "aliases": [term], "related": []})
        activate(item, {"source": "user_confirmation", "quote": term, "kind": "explicit_confirmation"}, 0)

    for candidate in _bounded_items(llm_candidates, 128, "LLM candidates"):
        if not isinstance(candidate, dict):
            rejected.append({"reason": "invalid_candidate"})
            continue
        term = _safe_term(candidate.get("term"))
        source, evidence = candidate.get("source"), candidate.get("evidence")
        if term is None:
            rejected.append({"reason": "unsafe_candidate_term"})
            continue
        if (not isinstance(source, str) or source not in raw_sources or not isinstance(evidence, str) or not 1 <= len(evidence) <= 500
                or evidence not in raw_sources[source]):
            rejected.append({"term": term, "reason": "missing_verbatim_source_evidence"})
            continue
        item = alias_index.get(_key(term))
        parent = _safe_term(candidate.get("parent")) if candidate.get("parent") is not None else None
        if parent and _key(parent) in alias_index:
            parent_item = alias_index[_key(parent)]
            valid_parent = (_key(parent_item["canonical"]) in entries
                            and any(_alias_match(_normal(evidence), a) for a in parent_item["aliases"]))
        else:
            valid_parent = False
        normalized_evidence = _normal(evidence)
        candidate_match = _grounded_matches(normalized_evidence, catalog).get(_key(item["canonical"])) if item else None
        grounded = candidate_match is not None
        if not grounded:
            if valid_parent:
                suggestions.append({"term": term, "parent": parent_item["canonical"], "relation": "llm_related_proposal",
                                    "source": source, "evidence": parent_item["canonical"], "requires_confirmation": True})
            else:
                rejected.append({"term": term, "reason": "unverified_term_or_alias"})
            continue
        evidence_start, evidence_end, _, _ = candidate_match
        activate(item, {"source": source, "quote": normalized_evidence[evidence_start:evidence_end],
                        "kind": "validated_llm_catalog_match"}, 1 if source == "question" else 2)
        candidate_aliases = candidate.get("aliases", [])
        if not isinstance(candidate_aliases, list) or len(candidate_aliases) > 16:
            rejected.append({"term": term, "reason": "invalid_aliases"})
            continue
        for value in candidate_aliases:
            alias = _safe_term(value)
            if alias is None:
                rejected.append({"term": term, "reason": "unsafe_candidate_alias"})
            elif _key(alias) not in {_key(v) for v in item["aliases"]}:
                suggestions.append({"term": alias, "parent": item["canonical"], "relation": "llm_unverified_alias",
                                    "source": source, "evidence": item["canonical"], "requires_confirmation": True})

    ordered = sorted(entries.values(), key=lambda e: (e["priority"], -len(e["evidence"]), _key(e["canonical"])))
    active_keys = set(entries)
    for entry in ordered:
        item = catalog.get(_key(entry["canonical"]))
        if item is None:
            continue
        for related in item["related"][:4]:
            related_item = catalog[_key(related)]
            if _key(related_item["canonical"]) not in active_keys:
                suggestions.append({"term": related_item["canonical"], "aliases": related_item["aliases"],
                                    "parent": entry["canonical"], "relation": "curated_one_hop",
                                    "source": entry["evidence"][0]["source"],
                                    "evidence": entry["evidence"][0]["quote"], "requires_confirmation": True})

    # First represent every activated concept once, then add observed spellings
    # and other aliases round-robin. Long expansions cannot crowd out anchors.
    hotwords: list[str] = []
    selected_keys: set[str] = set()
    candidates: list[tuple[dict[str, Any], str]] = [(entry, entry["canonical"]) for entry in ordered]
    for alias_index_in_entry in range(max((len(e["aliases"]) for e in ordered), default=0)):
        for entry in ordered:
            if alias_index_in_entry < len(entry["aliases"]):
                candidates.append((entry, entry["aliases"][alias_index_in_entry]))
    omitted_aliases = 0
    for entry, alias in candidates:
        if _key(alias) in selected_keys:
            continue
        proposed = ", ".join([*hotwords, alias])
        if len(hotwords) >= max_terms or len(proposed) > max_chars or len(proposed.encode("utf-8")) > max_prompt_tokens:
            omitted_aliases += 1
            continue
        hotwords.append(alias)
        entry["selected_aliases"].append(alias)
        selected_keys.add(_key(alias))
    unique_suggestions: dict[tuple[str, str, str], dict[str, Any]] = {}
    for suggestion in suggestions:
        key = (_key(suggestion["term"]), _key(suggestion["parent"]), suggestion["relation"])
        unique_suggestions.setdefault(key, suggestion)
    prompt = ", ".join(hotwords)
    profile: dict[str, Any] = {
        "version": VERSION, "catalog_version": catalog_meta["version"], "catalog_sha256": catalog_meta["sha256"],
        "source_hashes": {name: _sha(value) for name, value in raw_sources.items()},
        "source_normalization": "NFKC_and_collapsed_whitespace_for_matching_and_offsets",
        "hotwords": hotwords, "whisper_prompt": prompt, "entries": ordered,
        "suggestions": list(unique_suggestions.values())[:64], "rejected": rejected,
        "policy": "grounded_aliases_and_explicit_confirmations_only",
        "budget": {"max_terms": max_terms, "max_chars": max_chars, "max_prompt_tokens": max_prompt_tokens,
                   "token_budget_kind": "conservative_utf8_bytes_for_byte_based_tokenizers",
                   "selected_terms": len(hotwords), "prompt_chars": len(prompt),
                   "prompt_utf8_bytes": len(prompt.encode("utf-8")), "omitted_aliases": omitted_aliases},
    }
    profile["profile_hash"] = _sha(json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return profile
