"""Normalize language hints and inspect script/language signals without translating dialogue."""
from __future__ import annotations

import re
from typing import Any

_ALIASES = {
    "english": "en", "eng": "en", "hindi": "hi", "hin": "hi",
    "spa": "es", "fra": "fr", "fre": "fr", "deu": "de", "ger": "de",
    "ita": "it", "por": "pt", "jpn": "ja", "kor": "ko", "zho": "zh",
    "chi": "zh", "rus": "ru", "ara": "ar", "ben": "bn", "tam": "ta",
    "tel": "te", "mar": "mr", "urd": "ur",
}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_ALPHA_RE = re.compile(r"[A-Za-z]")
_ARABIC_URDU_RE = re.compile(r"[\u0600-\u06FF]")


def normalize_language(value: str | None) -> str:
    hint = (value or "").strip().lower().replace("_", "-")
    if hint in {"", "und", "auto", "unknown"}:
        return "auto"
    if hint in {"hinglish", "hi-en"}:
        return "hinglish"
    if re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})+", hint):
        hint = hint.split("-", 1)[0]
    return _ALIASES.get(hint, hint)


def detect_script_profile(text: str) -> dict[str, Any]:
    """Summarize Unicode script proportions in transcript text (no external calls)."""
    dev = len(_DEVANAGARI_RE.findall(text or ""))
    lat = len(_LATIN_ALPHA_RE.findall(text or ""))
    arab = len(_ARABIC_URDU_RE.findall(text or ""))
    total = dev + lat + arab
    return {
        "devanagari_chars": dev,
        "latin_chars": lat,
        "arabic_chars": arab,
        "devanagari_ratio": round(dev / total, 3) if total else 0.0,
        "latin_ratio": round(lat / total, 3) if total else 0.0,
        "arabic_ratio": round(arab / total, 3) if total else 0.0,
        "mixed_hindi_english_script": bool(dev >= 12 and lat >= 12 and (min(dev, lat) / total) >= 0.12),
    }
