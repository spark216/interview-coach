"""Reference-isolated preparation and paired evaluation of ASR context.

This module never runs a model, opens a holdout dataset, or builds context from an
answer. ``prepare`` freezes context arms before exporting separate TTS prompts.
``score`` requires a complete, hash-bound paired prediction set. All rates are
micro-averaged; synthetic prompt agreement is not human transcription accuracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict
from functools import partial
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from interview_data_factory.evaluation import (
    cluster_ratio_interval, edit_counts, mixed_tokens, normalized_characters, sequence_levenshtein,
)

DEFAULT_ARMS = ("baseline", "grounded", "overexpanded_control", "distractor_control")
AVAILABLE_ARMS = (*DEFAULT_ARMS, "budgeted_related")
_HASH = re.compile(r"[a-f0-9]{64}\Z")


def stable_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def verified_manifest(manifest: Path, prepared: Path) -> list[dict]:
    """Require the same frozen protocol and binding used at inference."""
    audit = json.loads(manifest.with_name("audio_audit.json").read_text(encoding="utf-8"))
    payload = manifest.read_bytes()
    if (hashlib.sha256(payload).hexdigest() != audit["audio_manifest_sha256"]
            or hashlib.sha256((prepared / "protocol.json").read_bytes()).hexdigest() != audit["prepared_protocol_sha256"]
            or audit.get("reference_text_copied") is not False):
        raise ValueError("Audio manifest does not match the frozen experiment")
    rows = [json.loads(line) for line in payload.decode("utf-8").splitlines() if line.strip()]
    if len(rows) != audit["cases"] or any(row.get("split") != "synthetic_dev" for row in rows):
        raise ValueError("Expected a complete synthetic audio manifest")
    return rows


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows), encoding="utf-8")


def _unique(values: list[str]) -> list[str]:
    seen, result = set(), []
    for value in values:
        key = unicodedata.normalize("NFKC", value).casefold().strip()
        if key and key not in seen:
            seen.add(key)
            result.append(value.strip())
    return result


def _budget(values: list[str], max_chars: int, max_terms: int = 32) -> list[str]:
    result = []
    for value in _unique(values):
        if len(result) >= max_terms:
            break
        if len(", ".join([*result, value])) <= max_chars:
            result.append(value)
    return result


def compile_context_arms(contexts: list[dict], distractor_pool: list[str], *,
                         arms: tuple[str, ...] = DEFAULT_ARMS,
                         build_fn: Callable | None = None) -> list[dict]:
    """Only resume/question/confirmed terms reach the context engine.

    Call this before reading/exporting answer items. The distractors are a fixed
    developer-written pool, not selected against answer references. The longer
    overexpanded arm intentionally changes context size and is not a clean
    length-controlled ablation; ``distractor_control`` is a bounded comparison.
    """
    if not arms or "baseline" not in arms or len(set(arms)) != len(arms) or set(arms) - set(AVAILABLE_ARMS):
        raise ValueError("Unique supported arms including baseline are required")
    if build_fn is None:
        from interview_data_factory.asr_context import build_context
        build_fn = build_context
    rows, seen = [], set()
    for context in contexts:
        context_id = context["id"]
        if context_id in seen:
            raise ValueError("Duplicate context id")
        seen.add(context_id)
        # Explicit projection is the leakage boundary: arbitrary other context
        # keys, benchmark items and answer text are never passed to build_fn.
        profile = build_fn(context["resume_text"], context.get("question_text", ""),
                           confirmed_terms=context.get("confirmed_terms", ()))
        grounded = list(profile["hotwords"])
        prompt = profile["whisper_prompt"]
        unrelated = [term for term in _unique(distractor_pool)
                     if term.casefold() not in {word.casefold() for word in grounded}]
        for arm in arms:
            arm_profile = profile
            if arm == "baseline":
                hotwords, arm_prompt = [], ""
            elif arm == "grounded":
                hotwords, arm_prompt = grounded, prompt
            elif arm == "overexpanded_control":
                hotwords = _budget([*grounded, *unrelated], 1024, 64)
                arm_prompt = ", ".join(hotwords)
            elif arm == "distractor_control":
                hotwords = _budget(unrelated, len(prompt), max(1, len(grounded)))
                arm_prompt = ", ".join(hotwords)
            else:
                suggestions = []
                for item in profile.get("suggestions", []):
                    if isinstance(item, str):
                        suggestions.append(item)
                    elif isinstance(item, dict):
                        term = item.get("canonical", item.get("term"))
                        if isinstance(term, str):
                            suggestions.append(term)
                # Recompile at the very same production budget, approving at
                # most four proposed concepts. This is an experimental arm,
                # never an assertion that the student used these technologies.
                approved = _unique([*context.get("confirmed_terms", ()), *suggestions[:4]])
                arm_profile = build_fn(context["resume_text"], context.get("question_text", ""),
                                       confirmed_terms=approved)
                hotwords = list(arm_profile["hotwords"])
                arm_prompt = arm_profile["whisper_prompt"]
            payload = {"context_id": context_id, "arm": arm, "hotwords": hotwords,
                       "whisper_prompt": arm_prompt, "profile_hash": arm_profile["profile_hash"],
                       "compiler_version": arm_profile.get("version"),
                       "catalog_version": arm_profile.get("catalog_version"),
                       "prompt_characters": len(arm_prompt), "hotword_count": len(hotwords),
                       "reference_accessed": False}
            rows.append({**payload, "context_hash": stable_hash(payload)})
    return rows


def prepare(config_path: Path, output: Path, *, arms: tuple[str, ...] | None = None,
            build_fn: Callable | None = None) -> dict:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    selected = tuple(arms or config.get("default_arms", DEFAULT_ARMS))
    if config.get("catalog_profile") not in (None, "demo"):
        raise ValueError("Unknown catalog profile")
    if build_fn is None and config.get("catalog_profile") == "demo":
        # Make the public example reproducible even in a development checkout
        # that also contains an unrelated, private terminology catalog.
        from interview_data_factory.asr_context import DEMO_CATALOG, build_context
        build_fn = partial(build_context, catalog_path=DEMO_CATALOG)
    # Build and freeze context with no access to config['items'].
    context_rows = compile_context_arms(config["contexts"], config["distractor_pool"],
                                        arms=selected, build_fn=build_fn)
    contexts = {row["id"]: row for row in config["contexts"]}
    terms = {term["id"]: term for term in config["terms"]}
    if len(contexts) != len(config["contexts"]) or len(terms) != len(config["terms"]):
        raise ValueError("Duplicate context/term id")
    distractor_ids = [key for key in terms if key.startswith("distractor_")]
    references, inference, synthesis, audio_cases, ids = [], [], [], [], set()
    for item in config["items"]:
        if item["id"] in ids or item["context_id"] not in contexts:
            raise ValueError("Duplicate case id or unknown context")
        ids.add(item["id"])
        context = contexts[item["context_id"]]
        tracked = _unique([*context["tracked_term_ids"], *distractor_ids])
        if set(tracked) - set(terms):
            raise ValueError("Unknown tracked term")
        language = item["language"]
        if language not in {"en", "zh", "mixed", "none"}:
            raise ValueError("Unsupported reference language")
        if (language == "none") != (item["text"] == ""):
            raise ValueError("Nonspeech references must be empty; speech references nonempty")
        if language == "none":
            kind, duration = item.get("audio_control"), item.get("duration_s")
            if kind not in {"silence", "noise_only"}:
                raise ValueError("Nonspeech cases require an explicit supported audio_control")
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 30:
                raise ValueError("Nonspeech controls require bounded finite duration_s")
            audio_cases.append({"case_id": item["id"], "audio_kind": kind, "duration_s": duration})
        else:
            if "audio_control" in item:
                raise ValueError("Speech cases cannot also declare an audio control")
            audio_cases.append({"case_id": item["id"], "audio_kind": "tts"})
        if item.get("parts") and mixed_tokens(" ".join(p[1] for p in item["parts"])) != mixed_tokens(item["text"]):
            raise ValueError("TTS parts and reference differ lexically")
        references.append({"case_id": item["id"], "context_id": item["context_id"],
                           "source_id": context["source_id"], "language": language,
                           "slice": item["slice"], "reference_text": item["text"],
                           "tracked_term_ids": tracked,
                           "reference_quality": "known_no_speech" if language == "none" else "synthetic_prompt_unreviewed"})
        for row in context_rows:
            if row["context_id"] == item["context_id"]:
                # No reference text, target-term labels, expected language or
                # expected recognition tokens in model request specifications.
                inference.append({"case_id": item["id"], **row})
        if language != "none":
            synthesis.append({key: item[key] for key in ("id", "language", "text", "parts") if key in item})
    if output.exists():
        raise FileExistsError("Use a new directory; frozen experiment inputs are immutable")
    output.mkdir(parents=True)
    write_jsonl(output / "contexts.jsonl", config["contexts"])
    write_jsonl(output / "context_arms.jsonl", context_rows)
    write_jsonl(output / "inference.jsonl", inference)
    write_jsonl(output / "references.jsonl", references)
    write_jsonl(output / "audio_cases.jsonl", audio_cases)
    write_json(output / "terms.json", config["terms"])
    write_json(output / "tts_config.json", {"version": config["version"], "voices": config["voices"], "items": synthesis})
    protocol = {"version": config["version"], "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest(),
                "compiler_versions": sorted({row["compiler_version"] for row in context_rows if row["compiler_version"]}),
                "catalog_versions": sorted({row["catalog_version"] for row in context_rows if row["catalog_version"]}),
                "preparer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "arms": list(selected), "cases": len(references), "speech_cases": len(synthesis),
                "sources": len({row["source_id"] for row in references}), "context_rows_sha256": stable_hash(context_rows),
                "reference_rows_sha256": stable_hash(references), "terms_sha256": stable_hash(config["terms"]),
                "audio_cases_sha256": stable_hash(audio_cases),
                "tts_config_sha256": hashlib.sha256((output / "tts_config.json").read_bytes()).hexdigest(),
                "holdout_accessed": False,
                "context_built_from_answers": False, "training_performed": False,
                "prediction_schema": {
                    "required": ["case_id", "arm", "model_id", "model_revision", "text", "context_hash", "audio_sha256", "decoding_hash"],
                    "decoding_hash": "Lowercase 64-character SHA-256 of canonical non-context decoding settings, identical across paired arms.",
                    "audio_sha256": "Lowercase SHA-256 of the exact WAV bytes, bound to audio_manifest.jsonl.",
                    "context_hash": "Exact frozen context_arms.jsonl context_hash for this source and arm.",
                    "status": "ok, silence, or failed; failed/silence text must be empty; failed rows cannot be omitted.",
                    "latency_s": "Optional finite nonnegative decoding duration; report timed sample denominator."},
                "limit": "Two preset TTS voices and spliced mixed speech; exploratory prompt agreement, not real-user accuracy.",
                "overexpanded_limit": "Longer than grounded: size and semantic relevance are confounded. Use distractor_control as an additional bounded comparison.",
                "distractor_limit": "Character/term count is bounded by grounded; exact tokenizer length and phonetic confusability are not matched.",
                "negation_limit": "Negation slice receives ordinary edit metrics; term recall alone does not verify semantic correctness."}
    write_json(output / "protocol.json", protocol)
    return protocol


def term_occurrences(text: str, terms: list[dict]) -> Counter:
    """Count nonoverlapping aliases, giving longer aliases first refusal.

    This avoids treating QLoRA's Chinese long form as a second LoRA occurrence,
    and avoids matching WAL inside 'wall' or LoRA inside 'Laura'. It remains a
    lexical metric; ordinary words identical to acronyms need listening review.
    """
    normalized = unicodedata.normalize("NFKC", text).casefold()
    candidates = []
    for term in terms:
        for alias in _unique(term["aliases"]):
            alias = unicodedata.normalize("NFKC", alias).casefold()
            pattern = re.escape(alias).replace(r"\ ", r"\s+")
            if re.match(r"[a-z0-9_]", alias):
                pattern = r"(?<![a-z0-9_])" + pattern
            if re.search(r"[a-z0-9_]$", alias):
                pattern += r"(?![a-z0-9_])"
            for match in re.finditer(pattern, normalized):
                candidates.append((match.start(), match.end(), term["id"]))
    accepted, counts = [], Counter()
    for start, end, term_id in sorted(set(candidates), key=lambda row: (-(row[1] - row[0]), row[0], row[2])):
        if not any(start < right and end > left for left, right in accepted):
            accepted.append((start, end))
            counts[term_id] += 1
    return counts


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(quantile * len(ordered)) - 1)]


def _aggregate(rows: list[dict]) -> dict:
    counts = Counter()
    for row in rows:
        counts.update(row["counts"])
    latencies = [row["latency_s"] for row in rows if row["latency_s"] is not None]
    def rate(numerator, denominator):
        return counts[numerator] / counts[denominator] if counts[denominator] else None
    hits = counts["matched_term_occurrences"]
    predicted = hits + counts["surplus_term_occurrences"]
    expected = counts["reference_term_occurrences"]
    return {"samples": len(rows), **dict(counts),
            "mixed_token_error_rate": rate("token_edits", "reference_tokens"),
            "character_error_rate": rate("character_edits", "reference_characters"),
            "english_wer": rate("english_edits", "english_words"),
            "chinese_cer": rate("chinese_edits", "chinese_characters"),
            "predicted_term_occurrences": predicted,
            "term_occurrence_precision": hits / predicted if predicted else None,
            "term_occurrence_recall": rate("matched_term_occurrences", "reference_term_occurrences"),
            "term_occurrence_f1": 2 * hits / (predicted + expected) if predicted + expected else None,
            "unspoken_term_case_insertion_rate": rate("unspoken_term_case_insertions", "unspoken_term_case_opportunities"),
            "distractor_case_insertion_rate": rate("distractor_case_insertions", "distractor_case_opportunities"),
            "nonspeech_nonempty_rate": rate("nonspeech_nonempty", "nonspeech_cases"),
            "speech_silence_rate": rate("speech_marked_silent", "speech_cases"),
            "decode_p50_s": statistics.median(latencies) if latencies else None,
            "decode_p95_s": _percentile(latencies, .95),
            "latency_samples": len(latencies),
            "rtf": sum(latencies) / counts["timed_audio_s"] if latencies and counts["timed_audio_s"] else None}


def _paired_deltas(base_rows: list[dict], candidate_rows: list[dict], draws: int, seed: int) -> dict:
    """Resample source totals instead of rebuilding every item and slice per draw."""
    groups = []
    for rows in (base_rows, candidate_rows):
        by_source = defaultdict(Counter)
        for row in rows:
            by_source[row["source_id"]].update(row["counts"])
        groups.append(by_source)
    base, trial = groups
    if base.keys() != trial.keys():
        raise ValueError("Expected paired sources")
    result = {}
    for metric, numerator, denominator in (
        ("mixed_TER", "token_edits", "reference_tokens"),
        ("term_recall", "matched_term_occurrences", "reference_term_occurrences"),
        ("unspoken_insertion", "unspoken_term_case_insertions", "unspoken_term_case_opportunities"),
    ):
        pairs = []
        for key in sorted(base):
            if base[key][denominator] != trial[key][denominator]:
                raise ValueError("Expected paired denominators")
            pairs.append((trial[key][numerator] - base[key][numerator], base[key][denominator]))
        total = sum(d for _, d in pairs)
        interval, valid = cluster_ratio_interval(pairs, draws, seed)
        result[metric] = {"delta": sum(n for n, _ in pairs) / total if total else None,
                          "ci95": interval, "valid_draws": valid}
    return result


def _expand_references(references: list[dict], audio_manifest: list[dict] | None) -> dict[str, dict]:
    original = {row["case_id"]: row for row in references}
    if len(original) != len(references) or not references:
        raise ValueError("Nonempty unique references required")
    if any(row.get("split") == "test" for row in references):
        raise ValueError("This development-only scorer rejects holdout test records")
    if audio_manifest is None:
        return original
    expanded = {}
    for audio in audio_manifest:
        if audio.get("split") == "test":
            raise ValueError("This development-only scorer rejects holdout test audio")
        case_id = audio.get("case_id", audio.get("id"))
        reference_id = audio.get("reference_case_id", case_id)
        digest = audio.get("audio_sha256", audio.get("sha256"))
        duration = audio.get("duration_s")
        if not isinstance(case_id, str) or case_id in expanded or reference_id not in original:
            raise ValueError("Audio manifest requires unique known cases/reference_case_id")
        if not isinstance(digest, str) or not _HASH.fullmatch(digest):
            raise ValueError("Audio manifest requires lowercase SHA-256")
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("Audio manifest requires positive finite duration_s")
        expanded[case_id] = {**original[reference_id], "case_id": case_id,
                             "audio_sha256": digest, "duration_s": duration,
                             "variant": audio.get("variant", "original")}
    # Subsetting the benchmark after seeing predictions would bias comparison.
    if {row.get("reference_case_id", row.get("case_id", row.get("id"))) for row in audio_manifest} != set(original):
        raise ValueError("Audio manifest must cover every frozen reference case")
    return expanded


def score_predictions(references: list[dict], predictions: list[dict], context_arms: list[dict], *,
                      terms: list[dict], required_arms: tuple[str, ...] = DEFAULT_ARMS,
                      audio_manifest: list[dict] | None = None,
                      bootstrap_samples: int = 2000, seed: int = 20261209,
                      verify_jiwer: bool = False) -> dict:
    check = None
    if verify_jiwer:
        from importlib.metadata import version
        import jiwer
        check = {"jiwer": version("jiwer"), "rapidfuzz": version("rapidfuzz"), "verified_predictions": 0}
    refs = _expand_references(references, audio_manifest)
    if isinstance(bootstrap_samples, bool) or not isinstance(bootstrap_samples, int) or not 0 <= bootstrap_samples <= 100000:
        raise ValueError("bootstrap_samples must be a bounded nonnegative integer")
    if not required_arms or "baseline" not in required_arms or len(set(required_arms)) != len(required_arms):
        raise ValueError("Unique arms including baseline required")
    if len({term["id"] for term in terms}) != len(terms):
        raise ValueError("Duplicate term id")
    known_terms = {term["id"] for term in terms}
    contexts = {}
    for row in context_arms:
        key = row["context_id"], row["arm"]
        if key in contexts:
            raise ValueError("Duplicate context arm")
        claimed = row["context_hash"]
        payload = {k: value for k, value in row.items() if k != "context_hash"}
        if claimed != stable_hash(payload):
            raise ValueError("Frozen context hash mismatch")
        contexts[key] = row
    grouped, revisions, seen = defaultdict(list), {}, set()
    for prediction in predictions:
        case_id, arm = prediction["case_id"], prediction["arm"]
        model_id, revision = prediction["model_id"], prediction["model_revision"]
        if not isinstance(model_id, str) or not model_id or not isinstance(revision, str) or not revision:
            raise ValueError("Explicit model id and revision required")
        if model_id in revisions and revisions[model_id] != revision:
            raise ValueError("A model comparison cannot mix model revisions")
        revisions[model_id] = revision
        if case_id not in refs or arm not in required_arms:
            raise ValueError("Unexpected prediction case/arm")
        key = model_id, case_id, arm
        if key in seen:
            raise ValueError("Duplicate prediction")
        seen.add(key)
        reference = refs[case_id]
        context = contexts.get((reference["context_id"], arm))
        if context is None or prediction.get("context_hash") != context["context_hash"]:
            raise ValueError("Prediction does not match frozen context")
        audio_hash = prediction.get("audio_sha256")
        if not isinstance(audio_hash, str) or not _HASH.fullmatch(audio_hash):
            raise ValueError("Every prediction requires an audio SHA-256")
        decoding_hash = prediction.get("decoding_hash")
        if not isinstance(decoding_hash, str) or not _HASH.fullmatch(decoding_hash):
            raise ValueError("Every prediction requires a non-context decoding SHA-256")
        if reference.get("audio_sha256") and audio_hash != reference["audio_sha256"]:
            raise ValueError("Prediction audio hash differs from manifest")
        status = prediction.get("status", "ok")
        if status not in {"ok", "silence", "failed"}:
            raise ValueError("Expected ok/silence/failed prediction status")
        hypothesis = prediction.get("text", "")
        if not isinstance(hypothesis, str) or (status in {"failed", "silence"} and hypothesis.strip()):
            raise ValueError("Failed/silence predictions must contain empty text")
        latency = prediction.get("latency_s")
        if latency is not None and (isinstance(latency, bool) or not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0):
            raise ValueError("latency_s must be finite and nonnegative")
        text, language = reference["reference_text"], reference["language"]
        ref_tokens, pred_tokens = mixed_tokens(text), mixed_tokens(hypothesis)
        ref_characters, pred_characters = normalized_characters(text), normalized_characters(hypothesis)
        subs, dels, ins = edit_counts(ref_tokens, pred_tokens)
        token_edits = subs + dels + ins
        char_edits = sequence_levenshtein(ref_characters, pred_characters)
        if check is not None:
            # Align normalized units separately so no edit can cross a case
            # boundary. Equal-cost paths may disagree on S/D/I, but never total edits.
            for aligned, distance in (
                (jiwer.process_words(" ".join(ref_tokens), " ".join(pred_tokens)), token_edits),
                (jiwer.process_characters("".join(ref_characters), "".join(pred_characters)), char_edits),
            ):
                if aligned.substitutions + aligned.deletions + aligned.insertions != distance:
                    raise ValueError("Independent alignment disagrees with edit totals")
            check["verified_predictions"] += 1
        tracked = set(reference["tracked_term_ids"])
        if tracked - known_terms:
            raise ValueError("Reference contains unknown tracked terms")
        ref_counts, hyp_counts = term_occurrences(text, terms), term_occurrences(hypothesis, terms)
        counts = {"token_edits": token_edits, "reference_tokens": len(ref_tokens),
                  "token_substitutions": subs, "token_deletions": dels, "token_insertions": ins,
                  "character_edits": char_edits, "reference_characters": len(ref_characters),
                  "english_edits": token_edits if language == "en" else 0,
                  "english_words": len(ref_tokens) if language == "en" else 0,
                  "chinese_edits": char_edits if language == "zh" else 0,
                  "chinese_characters": len(ref_characters) if language == "zh" else 0,
                  "reference_term_occurrences": sum(ref_counts[t] for t in tracked),
                  "matched_term_occurrences": sum(min(ref_counts[t], hyp_counts[t]) for t in tracked),
                  "unspoken_term_case_opportunities": sum(ref_counts[t] == 0 for t in tracked),
                  "unspoken_term_case_insertions": sum(ref_counts[t] == 0 and hyp_counts[t] > 0 for t in tracked),
                  "unspoken_term_occurrence_insertions": sum(hyp_counts[t] for t in tracked if ref_counts[t] == 0),
                  "surplus_term_occurrences": sum(max(0, hyp_counts[t] - ref_counts[t]) for t in tracked),
                  "distractor_case_opportunities": sum(t.startswith("distractor_") and ref_counts[t] == 0 for t in tracked),
                  "distractor_case_insertions": sum(t.startswith("distractor_") and ref_counts[t] == 0 and hyp_counts[t] > 0 for t in tracked),
                  "nonspeech_cases": int(language == "none"),
                  "nonspeech_nonempty": int(language == "none" and bool(hypothesis.strip())),
                  "speech_cases": int(language != "none"),
                  "speech_marked_silent": int(language != "none" and status == "silence"),
                  "failed_predictions": int(status == "failed"),
                  "timed_audio_s": reference.get("duration_s", 0) if latency is not None else 0}
        grouped[model_id, arm].append({"case_id": case_id, "source_id": reference["source_id"],
                                      "language": language, "slice": reference["slice"],
                                      "variant": reference.get("variant", "original"),
                                      "counts": counts, "audio_sha256": audio_hash,
                                      "decoding_hash": decoding_hash, "latency_s": latency})
    if not revisions:
        raise ValueError("Empty prediction set")
    for model_id in revisions:
        # Within one model report, reject decoding drift even when both arms
        # of a single case were changed in the same way.
        if len({row["decoding_hash"] for arm in required_arms for row in grouped[model_id, arm]}) != 1:
            raise ValueError("A model report cannot mix non-context decoding settings")
        for case_id in refs:
            hashes, decodings = set(), set()
            for arm in required_arms:
                if (model_id, case_id, arm) not in seen:
                    raise ValueError("Incomplete paired predictions; retain failed rows rather than dropping cases")
                row = next(row for row in grouped[model_id, arm] if row["case_id"] == case_id)
                hashes.add(row["audio_sha256"])
                decodings.add(row["decoding_hash"])
            if len(hashes) != 1 or len(decodings) > 1:
                raise ValueError("Paired arms must use identical audio and non-context decoding settings")
    results = []
    for (model_id, arm), rows in sorted(grouped.items()):
        slices = {}
        for field in ("language", "slice", "source_id", "variant"):
            slices[field] = {value: _aggregate([row for row in rows if row[field] == value])
                             for value in sorted({row[field] for row in rows})}
        results.append({"model_id": model_id, "model_revision": revisions[model_id], "arm": arm,
                        "overall": _aggregate(rows), "by": slices})
    comparisons = []
    for model_id in sorted(revisions):
        base_rows = grouped[model_id, "baseline"]
        sources = sorted({row["source_id"] for row in base_rows})
        for arm in required_arms:
            if arm == "baseline":
                continue
            candidate_rows = grouped[model_id, arm]
            base = _aggregate(base_rows)["mixed_token_error_rate"]
            candidate = _aggregate(candidate_rows)["mixed_token_error_rate"]
            deltas = _paired_deltas(base_rows, candidate_rows, bootstrap_samples, seed)
            comparisons.append({"model_id": model_id, "arm": arm, "baseline_arm": "baseline",
                                "mixed_TER_delta": candidate - base if base is not None and candidate is not None else None,
                                "mixed_TER_relative_reduction": (base - candidate) / base if base else None,
                                "source_cluster_bootstrap_95pct_delta": deltas["mixed_TER"]["ci95"],
                                "source_clusters": len(sources), "bootstrap_samples": deltas["mixed_TER"]["valid_draws"],
                                "paired_deltas": deltas, "bootstrap_seed": seed, "requested_draws": bootstrap_samples,
                                "interpretation": "Exploratory synthetic-source resampling. Project templates do not represent independent real speakers."})
    return {"schema_version": 1, "paired_cases": len(refs), "models": len(revisions),
            "arms": list(required_arms), "normalization": "NFKC, casefold; punctuation excluded; no semantic rewriting or Chinese script conversion",
            "wer_cer_scope": "English WER and Chinese CER use monolingual cases only; mixed TER uses Chinese characters and ASCII word tokens.",
            "term_metric_scope": "Longest nonoverlapping lexical aliases; insertions divided by term-case opportunities absent from the reference. Identical ordinary words and acronyms remain ambiguous.",
            "holdout_accessed": False, "is_human_gold_accuracy": False,
            "independent_alignment": check, "results": results, "comparisons": comparisons}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--config", type=Path, default=ROOT / "configs/asr-context-benchmark-v1.json")
    prep.add_argument("--output", type=Path, required=True)
    prep.add_argument("--arms", nargs="+", choices=AVAILABLE_ARMS)
    score = commands.add_parser("score")
    score.add_argument("--prepared", type=Path, required=True)
    score.add_argument("--predictions", type=Path, nargs="+", required=True)
    score.add_argument("--audio-manifest", type=Path, required=True,
                       help="Bound audio_manifest.jsonl with the adjacent audio_audit.json")
    score.add_argument("--output", type=Path, required=True)
    score.add_argument("--bootstrap-samples", type=int, default=2000)
    score.add_argument("--verify-jiwer", action="store_true",
                       help="Cross-check every character and mixed-token distance with JiWER 4")
    args = parser.parse_args()
    if args.action == "prepare":
        result = prepare(args.config, args.output, arms=tuple(args.arms) if args.arms else None)
    else:
        protocol = json.loads((args.prepared / "protocol.json").read_text(encoding="utf-8"))
        references = read_jsonl(args.prepared / "references.jsonl")
        contexts = read_jsonl(args.prepared / "context_arms.jsonl")
        if protocol.get("holdout_accessed") is not False or protocol.get("context_built_from_answers") is not False:
            raise ValueError("Expected reference-isolated development inputs")
        if stable_hash(references) != protocol["reference_rows_sha256"] or stable_hash(contexts) != protocol["context_rows_sha256"]:
            raise ValueError("Prepared inputs changed after freezing")
        if (stable_hash(read_jsonl(args.prepared / "audio_cases.jsonl")) != protocol["audio_cases_sha256"]
                or hashlib.sha256((args.prepared / "tts_config.json").read_bytes()).hexdigest() != protocol["tts_config_sha256"]):
            raise ValueError("Audio case mapping or TTS configuration changed after freezing")
        terms = json.loads((args.prepared / "terms.json").read_text(encoding="utf-8"))
        if stable_hash(terms) != protocol["terms_sha256"]:
            raise ValueError("Term scoring registry changed after freezing")
        result = score_predictions(references, [row for path in args.predictions for row in read_jsonl(path)], contexts,
                                   terms=terms,
                                   required_arms=tuple(protocol["arms"]), audio_manifest=verified_manifest(args.audio_manifest, args.prepared),
                                   bootstrap_samples=args.bootstrap_samples, verify_jiwer=args.verify_jiwer)
        if args.output.exists():
            raise FileExistsError("Refusing to overwrite an evaluation result")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_json(args.output, result)
    print(json.dumps({key: result[key] for key in ("cases", "speech_cases", "sources", "arms", "paired_cases", "models") if key in result}, ensure_ascii=False))


if __name__ == "__main__":
    main()
