"""Small, versioned ASR context wire format; resumes never cross this boundary."""
from __future__ import annotations

import base64
import binascii
import json
import hashlib
import re
import unicodedata
from typing import Any

CONTEXT_VERSION = "resume-context-v1"
MAX_CONTEXT_HEADER = 4096
_FIELDS = {"version", "profile_hash", "hotwords", "whisper_prompt", "language_policy"}


def validate_wire_context(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise ValueError("Invalid ASR context fields")
    if value["version"] != CONTEXT_VERSION:
        raise ValueError("Unsupported ASR context version")
    digest = value["profile_hash"]
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Invalid context hash")
    if not isinstance(value["language_policy"], str) or value["language_policy"] not in {"auto", "en", "zh"}:
        raise ValueError("Invalid context language policy")
    words = value["hotwords"]
    if not isinstance(words, list) or len(words) > 32:
        raise ValueError("Too many context terms")
    seen = set()
    for word in words:
        if not isinstance(word, str) or not 1 <= len(word) <= 64 or word != word.strip():
            raise ValueError("Invalid context term")
        if any(unicodedata.category(c)[0] not in {"L", "N"} and c not in " +#./()_-" for c in word):
            raise ValueError("Context terms must contain plain terminology")
        if "://" in word or ".." in word or word.startswith(("/", ".")):
            raise ValueError("Paths and URLs are not terminology")
        key = unicodedata.normalize("NFKC", word).casefold()
        if key in seen:
            raise ValueError("Duplicate context term")
        seen.add(key)
    if sum(map(len, words)) > 384:
        raise ValueError("Context term budget exceeded")
    prompt = value["whisper_prompt"]
    if not isinstance(prompt, str) or len(prompt) > 1024 or any(unicodedata.category(c)[0] == "C" for c in prompt):
        raise ValueError("Invalid context prompt")
    # The prompt is a term list, not an instruction supplied by an arbitrary client.
    if prompt != ", ".join(words):
        raise ValueError("Context prompt must equal the selected term list")
    result = {field: value[field] for field in ("version", "profile_hash", "hotwords", "whisper_prompt", "language_policy")}
    result["hotwords"] = list(words)
    return result


def encode_context_header(value: Any) -> str:
    normalized = validate_wire_context(value)
    raw = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    if len(encoded) > MAX_CONTEXT_HEADER:
        raise ValueError("ASR context header too large")
    return encoded


def decode_context_header(header: str) -> dict[str, Any]:
    if not isinstance(header, str) or not 1 <= len(header) <= MAX_CONTEXT_HEADER or not re.fullmatch(r"[A-Za-z0-9_-]+", header):
        raise ValueError("Invalid ASR context header")
    try:
        raw = base64.b64decode(header + "=" * (-len(header) % 4), altchars=b"-_", validate=True)
        def reject_duplicates(pairs):
            result = {}
            for key, item in pairs:
                if key in result:
                    raise ValueError("Duplicate ASR context fields")
                result[key] = item
            return result
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicates)
    except (binascii.Error, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid ASR context encoding") from exc
    result = validate_wire_context(value)
    if encode_context_header(result) != header:
        raise ValueError("ASR context encoding is not canonical")
    return result


def context_wire_hash(value: Any) -> str:
    """Bind the selected language policy as well as the profile/term list."""
    return hashlib.sha256(encode_context_header(value).encode("ascii")).hexdigest()


def effective_context_hash(value: Any) -> str:
    """Stable decoder-input identity, independent of provenance audit changes."""
    wire = validate_wire_context(value)
    effective = {key: item for key, item in wire.items() if key != "profile_hash"}
    raw = json.dumps(effective, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
