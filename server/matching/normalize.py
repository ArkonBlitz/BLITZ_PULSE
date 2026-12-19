from __future__ import annotations

import re
import unicodedata

_FEAT_PATTERN = re.compile(
    r"\s*[\(\[]?\s*(feat\.?|featuring|ft\.?)\s+[^)\]]*[\)\]]?", re.IGNORECASE
)
_EDITION_PATTERN = re.compile(
    r"\b(tv\s*size|game\s*size|full\s*ver(sion)?|short\s*ver(sion)?|ver(sion)?\.?)\b",
    re.IGNORECASE,
)
_BRACKET_PATTERN = re.compile(r"[\(\)\[\]\{\}]")
_SYMBOL_PATTERN = re.compile(r"[!！?？~〜・.,、。:：;；\"'\-_/\\]")
_WHITESPACE_PATTERN = re.compile(r"\s+")
_OPAQUE_FIELD = re.compile(r"^\$A[0-9]+:", re.IGNORECASE)


def opaque_metadata(*fields: str | None) -> bool:
    """Recognize a non-display field before truncating, indexing or forwarding it."""
    return any(isinstance(s, str) and _OPAQUE_FIELD.match(s.lstrip("\ufeff \t\r\n"))
               for s in fields)


def normalize(text: str) -> str:
    """Normalize an artist/title string for equality comparison and cache-key generation.

    Handles: full-width/half-width, case, feat./featuring, edition suffixes (TV Size / Game
    Size / Full ver. / short ver.), punctuation/symbols, whitespace.
    """
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", text)
    value = value.lower()
    value = _FEAT_PATTERN.sub(" ", value)
    value = _BRACKET_PATTERN.sub(" ", value)
    value = _EDITION_PATTERN.sub(" ", value)
    value = _SYMBOL_PATTERN.sub(" ", value)
    value = _WHITESPACE_PATTERN.sub(" ", value).strip()
    return value


def track_key(artist: str, title: str) -> str:
    return f"{normalize(artist)}|{normalize(title)}"
