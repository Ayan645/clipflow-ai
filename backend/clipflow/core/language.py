"""Normalize language hints without translating the underlying dialogue."""
from __future__ import annotations

import re

_ALIASES = {
    "english": "en", "eng": "en", "hindi": "hi", "hin": "hi",
    "spa": "es", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de",
    "ita": "it", "por": "pt", "jpn": "ja", "kor": "ko", "zho": "zh",
    "chi": "zh", "rus": "ru", "ara": "ar", "ben": "bn", "tam": "ta",
    "tel": "te", "mar": "mr", "urd": "ur",
}


def normalize_language(value: str | None) -> str:
    hint = (value or "").strip().lower().replace("_", "-")
    if hint in {"", "und", "auto", "unknown"}:
        return "auto"
    if hint in {"hinglish", "hi-en"}:
        return "hinglish"
    if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})+", hint):
        hint = hint.split("-", 1)[0]
    return _ALIASES.get(hint, hint)
