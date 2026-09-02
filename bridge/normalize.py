from __future__ import annotations

import re
import unicodedata

_WHITESPACE = re.compile(r"\s+")


def normalize(value: str) -> str:
    """Stable Unicode-aware equality normalization for live metadata."""
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return _WHITESPACE.sub(" ", value).strip()


def track_key(artist: str, title: str) -> str:
    return f"{normalize(artist)}|{normalize(title)}"

