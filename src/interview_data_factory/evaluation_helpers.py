from __future__ import annotations

import unicodedata


def normalize_for_terms(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()
