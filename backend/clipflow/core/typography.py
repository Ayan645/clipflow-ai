from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"

FONT_FAMILIES: dict[str, tuple[str, str | None]] = {
    "Inter": ("Inter.ttf", "Inter-Italic.ttf"),
    "Manrope": ("Manrope.ttf", None),
    "Montserrat": ("Montserrat.ttf", "Montserrat-Italic.ttf"),
    "DM Sans": ("DMSans.ttf", "DMSans-Italic.ttf"),
    "Playfair Display": ("PlayfairDisplay.ttf", "PlayfairDisplay-Italic.ttf"),
    "Cormorant Garamond": ("CormorantGaramond.ttf", "CormorantGaramond-Italic.ttf"),
    "Bebas Neue": ("BebasNeue-Regular.ttf", None),
}

SUBTITLE_STYLE_NAMES = (
    "cinematic_editorial",
    "modern_podcast",
    "vox_editorial",
    "documentary",
    "minimalist",
    "luxury_editorial",
    "vintage_film",
    "streamer_reaction",
    "gaming",
    "kinetic_typography",
    "emotional_storytelling",
    "clean_caption",
    "minimal_bar",
    "bold_pop",
    "karaoke_pill",
)

EMPHASIS_WORDS = {
    "secret", "truth", "never", "always", "mistake", "warning", "free", "proof",
    "growth", "profit", "revenue", "million", "billion", "crore", "lakh",
    "stop", "fastest", "biggest", "shocking", "exposed", "myth", "sach", "raaz",
    "everything", "changed", "different", "what", "insane", "unreal", "nobody",
    "why", "how", "exact", "remember", "broken", "lost", "won", "clutch",
}


def hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = (hex_color or "").lstrip("#")
    if len(h) == 6:
        try:
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha
        except ValueError:
            pass
    return 248, 250, 252, alpha


def contains_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def is_emphasis_token(word: str, campaign_terms: set[str] | None = None) -> bool:
    clean = re.sub(r"[^A-Za-z0-9%$₹?!]+", "", word).lower()
    if not clean:
        return False
    if any(ch.isdigit() or ch in "%$₹?!" for ch in word):
        return True
    if clean.rstrip("?!") in EMPHASIS_WORDS:
        return True
    if campaign_terms and clean.rstrip("?!") in campaign_terms:
        return True
    return False


@lru_cache(maxsize=192)
def load_editorial_font(
    family: str = "Inter",
    size: int = 48,
    weight: int = 600,
    italic: bool = False,
    devanagari: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(10, int(size))
    if devanagari:
        dev_candidates = [
            "/System/Library/Fonts/Kohinoor.ttc",
            "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
            "C:\\Windows\\Fonts\\NirmalaB.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
        ]
        for fp in dev_candidates:
            if Path(fp).exists():
                try:
                    return ImageFont.truetype(fp, size=size)
                except Exception:
                    continue

    norm_family = family.strip() if family in FONT_FAMILIES else "Inter"
    regular_file, italic_file = FONT_FAMILIES[norm_family]
    chosen_file = italic_file if (italic and italic_file) else regular_file
    font_path = FONTS_DIR / chosen_file

    if font_path.exists():
        try:
            font = ImageFont.truetype(str(font_path), size=size)
            try:
                axes = font.get_variation_axes()
                if axes:
                    vals = []
                    for a in axes:
                        name = a.get("name", b"")
                        name_str = name.decode("utf-8", errors="ignore") if isinstance(name, bytes) else str(name)
                        tag = a.get("tag", b"")
                        if tag == b"wght" or name_str.lower() == "weight":
                            lo = int(a.get("minimum", 100))
                            hi = int(a.get("maximum", 900))
                            vals.append(max(lo, min(hi, int(weight))))
                        elif tag == b"opsz" or "optical" in name_str.lower():
                            lo = int(a.get("minimum", 12))
                            hi = int(a.get("maximum", 72))
                            vals.append(max(lo, min(hi, size)))
                        else:
                            vals.append(int(a.get("default", 0)))
                    font.set_variation_by_axes(vals)
            except Exception:
                pass
            return font
        except Exception:
            pass

    sys_fallbacks = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Avenir Next.ttc",
        "C:\\Windows\\Fonts\\segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for fp in sys_fallbacks:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def ease_out_cubic(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    return 1.0 - (1.0 - x) ** 3


def ease_out_back(t: float) -> float:
    x = max(0.0, min(1.0, float(t)))
    c1 = 1.70158
    c3 = c1 + 1.0
    return min(1.06, 1.0 + c3 * ((x - 1.0) ** 3) + c1 * ((x - 1.0) ** 2))


def measure_tracked_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    letter_spacing: float = 0.0,
    stroke_width: int = 0,
    anchor: str | None = None,
) -> tuple[int, int]:
    if not text:
        return 0, 0
    if abs(letter_spacing) < 0.25 or len(text) <= 1 or contains_devanagari(text):
        kwargs = {"anchor": anchor} if anchor is not None else {}
        bb = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width, **kwargs)
        return max(1, bb[2] - bb[0]), max(1, bb[3] - bb[1])

    char_anchor = ("l" + anchor[1]) if (anchor and len(anchor) == 2) else None
    char_kwargs = {"anchor": char_anchor} if char_anchor is not None else {}
    total_w = 0.0
    max_h = 0
    for idx, ch in enumerate(text):
        bb = draw.textbbox((0, 0), ch, font=font, stroke_width=stroke_width, **char_kwargs)
        max_h = max(max_h, bb[3] - bb[1])
        try:
            adv = float(font.getlength(ch))
        except Exception:
            adv = float(bb[2] - bb[0])
        total_w += adv
        if idx < len(text) - 1:
            total_w += letter_spacing
    return max(1, int(math.ceil(total_w))), max(1, max_h)


def draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    *,
    letter_spacing: float = 0.0,
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int, int] = (0, 0, 0, 200),
    shadow_offset: tuple[int, int] = (0, 0),
    shadow_fill: tuple[int, int, int, int] = (0, 0, 0, 145),
    anchor: str | None = None,
) -> None:
    if not text:
        return
    x, y = xy
    use_native = abs(letter_spacing) < 0.25 or len(text) <= 1 or contains_devanagari(text)

    if use_native:
        kwargs = {"anchor": anchor} if anchor is not None else {}
        if shadow_offset != (0, 0):
            draw.text(
                (x + shadow_offset[0], y + shadow_offset[1]),
                text,
                font=font,
                fill=shadow_fill,
                stroke_width=stroke_width,
                stroke_fill=shadow_fill,
                **kwargs,
            )
        draw.text(
            (x, y),
            text,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill if stroke_width > 0 else None,
            **kwargs,
        )
        return

    char_anchor = ("l" + anchor[1]) if (anchor and len(anchor) == 2) else None
    char_kwargs = {"anchor": char_anchor} if char_anchor is not None else {}
    h_align = anchor[0] if (anchor and len(anchor) == 2) else "l"
    cursor_x = float(x)
    if h_align in ("m", "r"):
        total_w = 0.0
        for idx, ch in enumerate(text):
            try:
                adv = float(font.getlength(ch))
            except Exception:
                bb = draw.textbbox((0, 0), ch, font=font, stroke_width=stroke_width, **char_kwargs)
                adv = float(bb[2] - bb[0])
            total_w += adv + (letter_spacing if idx < len(text) - 1 else 0.0)
        cursor_x = float(x) - (total_w * 0.5 if h_align == "m" else total_w)

    for ch in text:
        if shadow_offset != (0, 0):
            draw.text(
                (cursor_x + shadow_offset[0], y + shadow_offset[1]),
                ch,
                font=font,
                fill=shadow_fill,
                stroke_width=stroke_width,
                stroke_fill=shadow_fill,
                **char_kwargs,
            )
        draw.text(
            (cursor_x, y),
            ch,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill if stroke_width > 0 else None,
            **char_kwargs,
        )
        try:
            adv = float(font.getlength(ch))
        except Exception:
            bb = draw.textbbox((0, 0), ch, font=font, stroke_width=stroke_width, **char_kwargs)
            adv = float(bb[2] - bb[0])
        cursor_x += adv + letter_spacing


def repair_word_timings(
    words: list[dict[str, Any]],
    *,
    min_duration_sec: float = 0.12,
    max_end_sec: float | None = None,
) -> list[dict[str, Any]]:
    """Monotonic single-pass repair for 0ms (end <= start) and ultra-short ASR word timings."""
    if not words:
        return []
    indexed = [
        (max(0.0, float(w.get("start", 0.0))), idx, {**w, "word": str(w.get("word", "")).strip()})
        for idx, w in enumerate(words)
        if str(w.get("word", "")).strip()
    ]
    if not indexed:
        return []
    indexed.sort(key=lambda item: (item[0], item[1]))
    items = [item[2] for item in indexed]
    min_dur = max(0.01, float(min_duration_sec))

    out: list[dict[str, Any]] = []
    prev_end = 0.0
    n = len(items)
    i = 0
    while i < n:
        item = items[i]
        raw_s = max(0.0, float(item.get("start", 0.0)))
        raw_e = float(item.get("end", raw_s))
        s_i = round(max(prev_end, raw_s), 4)
        next_s = max(0.0, float(items[i + 1].get("start", 0.0))) if i + 1 < n else None

        if raw_e > s_i and (raw_e - s_i) >= min_dur and (next_s is None or next_s > s_i + 0.045):
            e_i = raw_e
            if next_s is not None:
                e_i = min(e_i, next_s)
            if max_end_sec is not None and max_end_sec > s_i + 0.001:
                e_i = min(e_i, max_end_sec)
            e_i = round(max(s_i + 0.001, e_i), 4)
            out.append({**item, "start": s_i, "end": e_i})
            prev_end = e_i
            i += 1
            continue

        if next_s is None or next_s > s_i + 0.045:
            target_e = max(raw_e, s_i + min_dur)
            if next_s is not None:
                target_e = min(target_e, next_s)
            if max_end_sec is not None and max_end_sec > s_i + 0.001:
                target_e = min(target_e, max_end_sec)
            e_i = round(max(s_i + 0.001, target_e), 4)
            out.append({**item, "start": s_i, "end": e_i})
            prev_end = e_i
            i += 1
            continue

        # Cluster of k >= 2 tokens within <= 45ms of each other
        j = i + 1
        last_cluster_s = raw_s
        max_raw_e = raw_e
        while j < n:
            cand_s = max(0.0, float(items[j].get("start", 0.0)))
            if cand_s <= max(s_i, last_cluster_s) + 0.045:
                max_raw_e = max(max_raw_e, float(items[j].get("end", cand_s)))
                last_cluster_s = cand_s
                j += 1
            else:
                break
        k = j - i
        next_non_cluster_s = max(0.0, float(items[j].get("start", 0.0))) if j < n else 0.0
        cluster_end = max(next_non_cluster_s, max_raw_e, s_i + k * min_dur)
        if max_end_sec is not None and max_end_sec > s_i + k * 0.001:
            cluster_end = min(cluster_end, max_end_sec)
        avail = max(k * 0.001, cluster_end - s_i)
        step = (avail / k) if avail < k * 0.045 else max(0.045, avail / k)
        for idx_c in range(i, j):
            cs = round(prev_end if idx_c > i else s_i, 4)
            ce = round(max(cs + 0.001, cs + step), 4)
            out.append({**items[idx_c], "start": cs, "end": ce})
            prev_end = ce
        i = j
    return out


def exclusive_word_timings(words: list[dict[str, Any]], end_sec: float) -> list[dict[str, Any]]:
    """Keep half-open speech cues without extending captions into pauses."""
    tokens = []
    for entry in words:
        start, end = max(0.0, float(entry["start"])), min(end_sec, float(entry["end"]))
        parts = str(entry["word"]).split()
        if end <= start or not parts:
            continue
        period = (end - start) / len(parts)
        tokens.extend(
            {"word": word, "start": start + i * period, "end": start + (i + 1) * period}
            for i, word in enumerate(parts)
        )
    tokens.sort(key=lambda word: word["start"])
    for word, following in zip(tokens, tokens[1:]):
        word["end"] = min(word["end"], following["start"])
    return [word for word in tokens if word["start"] < word["end"]]


def group_semantic_phrases(
    words: list[dict[str, Any]],
    *,
    style: str = "modern_podcast",
    max_words: int = 4,
    caption_mode: str = "auto",
    min_word_duration_sec: float = 0.0,
) -> list[dict[str, Any]]:
    """Group timed words into single-word cues (default for podcast/editorial) or phrases."""
    if not words:
        return []

    single_word_styles = {
        "modern_podcast",
        "studio_podcast",
        "streamer_reaction",
        "gaming",
        "kinetic_typography",
        "cinematic_editorial",
        "emotional_storytelling",
        "luxury_editorial",
        "documentary",
        "minimalist",
    }
    eff_mode = caption_mode.lower().strip() if caption_mode else "auto"
    if eff_mode == "single_word" or max_words == 1 or (eff_mode == "auto" and style in single_word_styles):
        non_empty = [
            {**w, "word": str(w.get("word", "")).strip(), "start": float(w["start"]), "end": float(w["end"])}
            for w in words
            if str(w.get("word", "")).strip()
        ]
        if not non_empty:
            return []
        has_zero_dur = any(w["end"] <= w["start"] for w in non_empty)
        if min_word_duration_sec > 0.0:
            valid = repair_word_timings(non_empty, min_duration_sec=min_word_duration_sec)
        elif has_zero_dur:
            # Repair zero-duration tokens without altering unrelated positive intervals
            valid = repair_word_timings(non_empty, min_duration_sec=0.12)
        else:
            valid = non_empty
        cues: list[dict[str, Any]] = []
        for idx, item in enumerate(valid):
            s = item["start"]
            e = item["end"]
            if idx + 1 < len(valid):
                e = min(e, valid[idx + 1]["start"])
            if e > s:
                cues.append({"start": s, "end": e, "single": True, "words": [dict(item, end=e)]})
        return cues

    long_editorial_styles = {
        "cinematic_editorial",
        "vox_editorial",
        "documentary",
        "minimalist",
        "luxury_editorial",
        "vintage_film",
        "emotional_storytelling",
        "clean_caption",
    }
    target_max_words = max(max_words, 6) if style in long_editorial_styles else max(2, min(max_words, 4))
    max_chars = 34 if style in long_editorial_styles else 21

    phrases: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    for idx, w in enumerate(words):
        token = str(w.get("word", "")).strip()
        if not token:
            continue
        item = {"word": token, "start": float(w["start"]), "end": float(w["end"])}
        if buf:
            pause = item["start"] - float(buf[-1]["end"])
            if pause >= 0.28 and len(buf) >= 2:
                phrases.append({"start": buf[0]["start"], "end": buf[-1]["end"], "words": list(buf)})
                buf = []
        buf.append(item)
        char_len = sum(len(x["word"]) for x in buf) + len(buf)
        ends_punct = token.endswith((".", "!", "?", ",", ";", ":"))
        next_pause = (
            float(words[idx + 1]["start"]) - item["end"]
            if idx + 1 < len(words)
            else 0.0
        )
        soft_break = ends_punct or next_pause >= 0.30
        if len(buf) >= target_max_words or char_len >= max_chars or (soft_break and len(buf) >= 2):
            phrases.append({"start": buf[0]["start"], "end": buf[-1]["end"], "words": list(buf)})
            buf = []
    if buf:
        phrases.append({"start": buf[0]["start"], "end": buf[-1]["end"], "words": list(buf)})
    return phrases


def _apply_alpha_scale(img: Image.Image, opacity: float) -> Image.Image:
    if opacity >= 0.99:
        return img
    op = max(0.0, min(1.0, float(opacity)))
    arr = np.array(img, dtype=np.uint8)
    arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * op).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def _centered_x(canvas_w: int, line_w: float, safe_left: int, safe_right: int) -> float:
    """Center visually at canvas midpoint while staying strictly inside platform safe margins."""
    ideal = (canvas_w - line_w) * 0.5
    max_x = max(float(safe_left), float(safe_right) - line_w)
    return max(float(safe_left), min(max_x, ideal))


def _row_ink_bottom(
    draw: ImageDraw.ImageDraw,
    tokens: list[tuple[Any, ...]],
    y_cur: int,
    stroke_w: int,
) -> float:
    bottom = float(y_cur)
    for tok in tokens:
        t_txt, t_fnt = tok[0], tok[1]
        try:
            bb = draw.textbbox((0, y_cur), t_txt, font=t_fnt, stroke_width=stroke_w)
            bottom = max(bottom, float(bb[3]))
        except Exception:
            pass
    return bottom


def _draw_tapered_underline(
    draw: ImageDraw.ImageDraw,
    x0: float,
    x1: float,
    y: float,
    color: tuple[int, int, int, int],
    progress: float = 1.0,
    scale: float = 1.0,
) -> None:
    p = max(0.0, min(1.0, progress))
    if p <= 0.05 or x1 <= x0 + 6:
        return
    span = (x1 - x0) * p
    steps = max(12, int(span / 8))
    pts: list[tuple[float, float]] = []
    widths: list[float] = []
    arch = max(1.5, 4.0 * scale)
    for i in range(steps + 1):
        u = i / steps
        px = x0 + span * u
        # Gentle editorial sweep curve, thicker near middle-left, tapering at ends
        py = y - arch * math.sin(math.pi * u)
        thick = max(1.5, (4.2 * scale) * (0.45 + 0.75 * math.sin(math.pi * u)))
        pts.append((px, py))
        widths.append(thick)
    for i in range(len(pts) - 1):
        draw.line([pts[i], pts[i + 1]], fill=color, width=max(1, int(round(widths[i]))))


def sample_region_luminance(canvas_bgr: np.ndarray, y0: int, y1: int, x0: int, x1: int) -> float:
    h, w = canvas_bgr.shape[:2]
    yc0 = max(0, min(h - 1, y0))
    yc1 = max(yc0 + 1, min(h, y1))
    xc0 = max(0, min(w - 1, x0))
    xc1 = max(xc0 + 1, min(w, x1))
    patch = canvas_bgr[yc0:yc1:4, xc0:xc1:4]
    if patch.size == 0:
        return 60.0
    b = patch[:, :, 0].astype(np.float32)
    g = patch[:, :, 1].astype(np.float32)
    r = patch[:, :, 2].astype(np.float32)
    return float(np.mean(0.114 * b + 0.587 * g + 0.299 * r))


def render_editorial_subtitle_strip(
    width: int,
    strip_h: int,
    chunk_words: list[dict[str, Any]],
    active_word_idx: int,
    style: str,
    font_size: int,
    primary_color: str,
    highlight_color: str,
    *,
    safe_left: int,
    safe_right: int,
    scale_factor: float = 1.0,
    emphasis_terms: set[str] | None = None,
    font_family: str = "Inter",
    secondary_font_family: str = "Playfair Display",
    font_weight: int = 600,
    letter_spacing: float = 0.0,
    line_spacing: float = 1.22,
    subtitle_animation: str = "fade_rise",
    anim_progress: float = 1.0,
    bg_luminance: float = 60.0,
    auto_contrast: bool = True,
) -> tuple[Image.Image, int]:
    """
    Render a Premiere/After Effects quality typography caption strip with mixed weights,
    serif/sans hierarchy, tracked spacing, tapered brush underlines, and eased motion.
    Returns (RGBA Image, vertical y_shift_px).
    """
    img = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if not chunk_words:
        return img, 0

    single_word_render_styles = {
        "studio_podcast",
        "modern_podcast",
        "cinematic_editorial",
        "emotional_storytelling",
        "luxury_editorial",
        "documentary",
        "kinetic_typography",
        "minimalist",
        "vox_editorial",
    }
    accent = subtitle_animation == "dialogue_accent"
    steady = subtitle_animation == "steady" or accent
    if len(chunk_words) == 1 and (style in single_word_render_styles or steady):
        tok = chunk_words[0]
        text = str(tok["word"]).strip()
        if not text:
            return img, 0
        p_raw = max(0.0, min(1.0, float(anim_progress)))
        p = min(1.0, p_raw * 2.8)
        eased = ease_out_cubic(p)
        has_dev = contains_devanagari(text)
        is_emph = is_emphasis_token(text, emphasis_terms)
        max_w = max(80, safe_right - safe_left)
        trk_u = letter_spacing * scale_factor
        underline_u = False

        if steady:
            serif_emphasis = style in {"cinematic_editorial", "emotional_storytelling"} and is_emph and not has_dev
            fam_u = secondary_font_family if serif_emphasis else font_family
            italic_u = serif_emphasis
            weight_u = 700 if serif_emphasis else max(750, font_weight)
            col_u = (*hex_to_rgba(primary_color)[:3], round(240 + 15 * eased))
            size = max(20, round(font_size * scale_factor * (1.32 if accent else 1.0)))
            if accent:
                fam_u, weight_u, italic_u = "Montserrat", 850, False
            # Use the shaped word so font kerning and non-Latin clusters are preserved.
            trk_u = 0
        elif style in {"cinematic_editorial", "emotional_storytelling"}:
            if style == "cinematic_editorial" and font_family in {"DM Sans", "Inter", "Manrope"} and font_family == "DM Sans":
                fam_u = "DM Sans"
                italic_u = False
                weight_u = min(900, max(700, font_weight) + (100 if is_emph else 0))
                scale_u = 1.16
                col_u = (244, 233, 210, round(222 + 33 * eased)) if is_emph else (250, 247, 240, round(222 + 33 * eased))
            else:
                fam_u = secondary_font_family if secondary_font_family in {"Playfair Display", "Cormorant Garamond"} else "Cormorant Garamond"
                if is_emph and any(ch.isdigit() or ch in "%$£€" for ch in text):
                    fam_u = "Montserrat"
                    italic_u, weight_u, scale_u = False, 800, 1.18
                else:
                    italic_u, weight_u, scale_u = True, 600, 1.24
                col_u = (250, 245, 235, round(215 + 40 * eased))
            size = max(24, round(font_size * scale_factor * scale_u))
        elif style == "luxury_editorial":
            fam_u = secondary_font_family if secondary_font_family in {"Playfair Display", "Cormorant Garamond"} else "Playfair Display"
            italic_u, weight_u = True, 700
            col_u = (250, 247, 240, round(220 + 35 * eased))
            size = max(24, round(font_size * scale_factor * 1.22))
            underline_u = is_emph
        elif style == "kinetic_typography":
            fam_u = font_family if font_family in FONT_FAMILIES else "Manrope"
            if fam_u == "Bebas Neue" and not has_dev:
                text = text.upper()
            italic_u, weight_u = False, 800
            col_u = (250, 248, 242, round(235 + 20 * eased))
            pop_s = 1.0 + (0.06 * (1.0 - eased) if (is_emph and p_raw < 0.45) else (0.04 if is_emph else 0.0))
            size = max(24, round(font_size * scale_factor * 1.24 * pop_s))
        elif style in {"documentary", "minimalist"}:
            fam_u = font_family if font_family in FONT_FAMILIES else ("DM Sans" if style == "documentary" else "Inter")
            italic_u = False
            base_w = 600 if style == "documentary" else max(500, font_weight)
            weight_u = min(900, base_w + (100 if is_emph else 0))
            raw_c = hex_to_rgba(primary_color)
            rgb_u = (248, 246, 240) if (raw_c[0] + raw_c[1] + raw_c[2]) / 3.0 < 140.0 else raw_c[:3]
            col_u = (*rgb_u, round(220 + 35 * eased))
            size = max(22, round(font_size * scale_factor * 1.14))
        elif style == "vox_editorial":
            fam_u = font_family if font_family in FONT_FAMILIES else "DM Sans"
            italic_u = False
            weight_u = min(900, max(700, font_weight) + (100 if is_emph else 0))
            raw_c = hex_to_rgba(primary_color)
            rgb_u = (248, 246, 240) if (raw_c[0] + raw_c[1] + raw_c[2]) / 3.0 < 140.0 else raw_c[:3]
            col_u = (*rgb_u, round(225 + 30 * eased))
            size = max(20, round(font_size * scale_factor * 1.16))
        elif style == "modern_podcast":
            fam_u = font_family if font_family in FONT_FAMILIES else "Inter"
            italic_u = False
            weight_u = min(900, max(700, font_weight) + (100 if is_emph else 0))
            raw_c = hex_to_rgba(primary_color)
            rgb_u = (248, 246, 240) if (raw_c[0] + raw_c[1] + raw_c[2]) / 3.0 < 140.0 else (248, 246, 240) if primary_color.upper() in {"#FFFFFF", "#F8FAFC", "#F8F6F0"} else raw_c[:3]
            col_u = (*rgb_u, round(225 + 30 * eased))
            size = max(20, round(font_size * scale_factor * 1.15))
            if abs(letter_spacing) < 0.05:
                trk_u = -0.8 * scale_factor
        else:  # flagship studio_podcast
            fam_u = font_family if font_family in FONT_FAMILIES else "Inter"
            italic_u = False
            weight_u = min(900, max(700, font_weight) + (100 if is_emph else 0))
            col_u = (*hex_to_rgba(primary_color)[:3], round(238 + 17 * eased))
            size = max(16, round(font_size * scale_factor))

        stroke_u = max(1, round(1.0 * scale_factor)) if (auto_contrast and bg_luminance > 155.0) else 0
        stroke_col = (10, 12, 16, 90)
        font = load_editorial_font(fam_u, size, weight=weight_u, italic=italic_u, devanagari=has_dev)
        width_px, _ = measure_tracked_text(draw, text, font, letter_spacing=trk_u, stroke_width=stroke_u, anchor="ms")
        if width_px > max_w:
            min_fit = 8 if steady else max(14, round(28 * scale_factor))
            fit_sz = max(min_fit, int(size * max_w / max(1, width_px)))
            font = load_editorial_font(fam_u, fit_sz, weight=weight_u, italic=italic_u, devanagari=has_dev)
            width_px, _ = measure_tracked_text(draw, text, font, letter_spacing=trk_u, stroke_width=stroke_u, anchor="ms")
            size = fit_sz

        cx_p = (safe_left + safe_right) / 2.0
        anchor = "ms"
        try:
            cap_height = max(10, -font.getbbox("H", anchor="ls")[1])
        except Exception:
            cap_height = max(10, round(size * 0.72))
        cy_p = round(strip_h * 0.5 + cap_height * 0.46)

        # Clean baseline clip-mask reveal: retain >= 88% glyph ink on entry frame
        max_travel = 14.0 if subtitle_animation == "kinetic_slice_blur" else 10.0
        travel = 0 if steady else round((1.0 - eased) * min(cap_height * 0.11, max_travel * scale_factor))
        try:
            ink_box = font.getbbox(text, anchor=anchor)
            desc_bot = max(2, ink_box[3])
        except Exception:
            desc_bot = max(2, round(size * 0.22))
        matte_bottom = min(strip_h, round(cy_p + desc_bot))

        # Crisp drop shadow pass (offset (0, 3px @ 1080p), soft blur)
        shadow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        shadow_draw = ImageDraw.Draw(shadow_layer)
        sh_y = cy_p + travel + max(1, round(3.0 * scale_factor))
        draw_tracked_text(
            shadow_draw,
            (cx_p, sh_y),
            text,
            font,
            (8, 10, 14, round(148 * (0.75 + 0.25 * eased))),
            letter_spacing=trk_u,
            stroke_width=stroke_u,
            stroke_fill=(8, 10, 14, 148),
            anchor=anchor,
        )
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(max(1.0, 2.6 * scale_factor)))
        sh_arr = np.array(shadow_layer, dtype=np.uint8)
        sh_arr[min(strip_h, matte_bottom + max(2, round(5 * scale_factor))):, :, 3] = 0
        shadow_layer = Image.fromarray(sh_arr, mode="RGBA")

        # Main crisp glyph layer clipped cleanly at the optical baseline matte
        glyph_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        glyph_draw = ImageDraw.Draw(glyph_layer)
        draw_tracked_text(
            glyph_draw,
            (cx_p, cy_p + travel),
            text,
            font,
            col_u,
            letter_spacing=trk_u,
            stroke_width=stroke_u,
            stroke_fill=stroke_col,
            anchor=anchor,
        )
        g_arr = np.array(glyph_layer, dtype=np.uint8)
        g_arr[matte_bottom:, :, 3] = 0
        glyph_layer = Image.fromarray(g_arr, mode="RGBA")

        # Optional <= 2px directional vertical onset blur strictly on entry frames of emphasis tokens
        if subtitle_animation == "kinetic_slice_blur" and is_emph and p_raw < 0.35:
            blur_px = max(1, min(2, round(2.0 * scale_factor)))
            gf = np.array(glyph_layer, dtype=np.float32)
            if blur_px == 1:
                pad = np.pad(gf, ((1, 1), (0, 0), (0, 0)), mode="constant")
                gf = 0.25 * pad[:-2] + 0.50 * pad[1:-1] + 0.25 * pad[2:]
            else:
                pad = np.pad(gf, ((2, 2), (0, 0), (0, 0)), mode="constant")
                gf = (
                    0.15 * pad[:-4]
                    + 0.20 * pad[1:-3]
                    + 0.30 * pad[2:-2]
                    + 0.20 * pad[3:-1]
                    + 0.15 * pad[4:]
                )
            glyph_layer = Image.fromarray(np.clip(gf, 0, 255).astype(np.uint8), mode="RGBA")

        img = Image.alpha_composite(shadow_layer, glyph_layer)
        if accent:
            # Reveal a single keyline under the current word. The baseline stays fixed.
            length = min(width_px, max_w) * 0.82
            rule_left = cx_p - length * 0.5
            rule_y = min(strip_h - 4, cy_p + desc_bot + max(4, round(10 * scale_factor)))
            rule_right = rule_left + length * p_raw
            if rule_right > rule_left + 1:
                ImageDraw.Draw(img).rounded_rectangle(
                    (rule_left, rule_y, rule_right, rule_y + max(1, round(3 * scale_factor))),
                    radius=max(1, round(2 * scale_factor)), fill=(233, 184, 116, 235),
                )
        if underline_u:
            draw_u = ImageDraw.Draw(img)
            ux0 = cx_p - width_px * 0.5
            _draw_tapered_underline(
                draw_u,
                ux0,
                ux0 + width_px,
                cy_p + max(6, round(10 * scale_factor)),
                (198, 68, 52, 240),
                progress=ease_out_cubic(min(1.0, p * 1.15)),
                scale=scale_factor,
            )
        return img, 0

    full_text = " ".join(str(w.get("word", "")) for w in chunk_words)
    has_dev = contains_devanagari(full_text)
    s_px = max(14, int(round(font_size * scale_factor)))
    max_line_w = max(int(round(320 * scale_factor)), safe_right - safe_left)

    p = max(0.0, min(1.0, float(anim_progress)))
    eased = ease_out_cubic(p)
    pop_eased = ease_out_back(p) if subtitle_animation in {"kinetic_pop", "scale_settle"} else eased
    alpha_fade = 1.0 if subtitle_animation == "none" else min(1.0, 0.22 + 0.78 * eased)
    y_shift = 0
    if subtitle_animation in {"fade_rise", "kinetic_pop"} and p < 0.99:
        y_shift = int(round((1.0 - eased) * 14.0 * scale_factor))

    prim_rgba = hex_to_rgba(primary_color, 255)
    hi_rgba = hex_to_rgba(highlight_color, 255)

    # Identify focal/emphasis tokens selectively (avoid highlighting every word unnecessarily)
    n_tok = len(chunk_words)
    emph_flags = [is_emphasis_token(str(w["word"]), emphasis_terms) for w in chunk_words]
    if not any(emph_flags) and style in {"modern_podcast", "cinematic_editorial", "streamer_reaction"} and n_tok >= 2:
        # Highlight only the closing payoff token when semantic emphasis isn't explicitly flagged
        emph_flags[-1] = True

    # Build typographic rows according to editorial aesthetic
    # Each row tuple: (tokens_list, row_meta_dict)
    # token tuple: (text, font, color_rgba, tracking_px, is_focal)
    rows: list[tuple[list[tuple[str, Any, tuple[int, int, int, int], float, bool]], dict[str, Any]]] = []

    if style == "cinematic_editorial":
        # 3-tier composition matching cinematic editorial reference:
        # Tier 1: small clean sans lead-in -> Tier 2: Italic Serif centerpiece -> Tier 3: bold uppercase payoff
        lead_font = load_editorial_font(
            "Inter" if font_family in {"Playfair Display", "Cormorant Garamond"} else font_family,
            max(13, int(round(s_px * 0.56))),
            weight=400,
            devanagari=has_dev,
        )
        serif_fam = secondary_font_family if secondary_font_family in {"Playfair Display", "Cormorant Garamond"} else "Cormorant Garamond"
        mid_font = load_editorial_font(serif_fam, int(round(s_px * 1.08)), weight=600, italic=True, devanagari=has_dev)
        pay_fam = "Montserrat" if not has_dev else "Inter"
        pay_font = load_editorial_font(pay_fam, int(round(s_px * 0.88)), weight=700, devanagari=has_dev)

        words_str = [str(w["word"]) for w in chunk_words]
        if n_tok >= 4:
            split1 = 2 if n_tok >= 5 else 1
            split2 = n_tok - 1
            lead_txt = " ".join(words_str[:split1])
            mid_txt = " ".join(words_str[split1:split2])
            pay_txt = words_str[split2].upper() if not has_dev else words_str[split2]
            rows.append(([(lead_txt, lead_font, (226, 232, 240, 225), (0.8 + letter_spacing) * scale_factor, False)], {"underline": False}))
            rows.append(([(mid_txt, mid_font, prim_rgba, letter_spacing * scale_factor, False)], {"underline": False}))
            rows.append(([(pay_txt, pay_font, prim_rgba, (2.4 + letter_spacing) * scale_factor, True)], {"underline": False}))
        elif n_tok >= 2:
            mid_txt = " ".join(words_str[:-1])
            pay_txt = words_str[-1].upper() if not has_dev else words_str[-1]
            rows.append(([(mid_txt, mid_font, prim_rgba, letter_spacing * scale_factor, False)], {"underline": False}))
            rows.append(([(pay_txt, pay_font, hi_rgba if emph_flags[-1] else prim_rgba, (2.0 + letter_spacing) * scale_factor, True)], {"underline": False}))
        else:
            rows.append(([(words_str[0], mid_font, prim_rgba, letter_spacing * scale_factor, True)], {"underline": False}))

    elif style in {"luxury_editorial", "vintage_film"}:
        # Top: wide-tracked small uppercase eyebrow -> Bottom: generous italic editorial serif + optional brush underline
        sans_fam = font_family if font_family in {"DM Sans", "Inter", "Manrope"} else "DM Sans"
        serif_fam = secondary_font_family if secondary_font_family in {"Playfair Display", "Cormorant Garamond"} else (
            "Playfair Display" if style == "luxury_editorial" else "Cormorant Garamond"
        )
        top_font = load_editorial_font(sans_fam, max(12, int(round(s_px * 0.48))), weight=500, devanagari=has_dev)
        bot_font = load_editorial_font(serif_fam, int(round(s_px * 1.12)), weight=600, italic=True, devanagari=has_dev)
        top_color = (214, 198, 165, 238) if style == "vintage_film" else (228, 228, 231, 228)
        underline_col = (185, 56, 41, 235) if primary_color.upper() in {"#18181B", "#FFFFFF", "#F8FAFC"} else hi_rgba

        words_str = [str(w["word"]) for w in chunk_words]
        cut = max(1, min(len(words_str) - 1, len(words_str) // 2)) if len(words_str) >= 2 else 0
        if cut > 0:
            eyebrow = " ".join(words_str[:cut]).upper() if not has_dev else " ".join(words_str[:cut])
            main_ln = " ".join(words_str[cut:])
            rows.append(([(eyebrow, top_font, top_color, (3.4 + letter_spacing) * scale_factor, False)], {"underline": False}))
            rows.append(([(main_ln, bot_font, prim_rgba, letter_spacing * scale_factor, True)], {"underline": style == "luxury_editorial", "underline_color": underline_col}))
        else:
            rows.append(([(words_str[0], bot_font, prim_rgba, letter_spacing * scale_factor, True)], {"underline": style == "luxury_editorial", "underline_color": underline_col}))

    elif style in {"streamer_reaction", "bold_pop"}:
        # Crisp stacked uppercase white lead above bold coral-orange/accent impact payoff
        lead_font = load_editorial_font(
            "Montserrat" if not has_dev else "Inter",
            int(round(s_px * 0.82)),
            weight=800,
            devanagari=has_dev,
        )
        impact_fam = "Bebas Neue" if (not has_dev and font_family == "Bebas Neue") else "Montserrat"
        scale_pop = 1.0 + 0.08 * (pop_eased - 0.5) if p < 0.99 else 1.0
        impact_font = load_editorial_font(
            impact_fam,
            int(round(s_px * 1.24 * scale_pop)),
            weight=800,
            devanagari=has_dev,
        )
        accent = (255, 107, 74, 255) if highlight_color.upper() == "#FACC15" else hi_rgba
        words_str = [w["word"].upper() if not has_dev else w["word"] for w in chunk_words]
        if len(words_str) >= 2:
            rows.append(([(" ".join(words_str[:-1]), lead_font, prim_rgba, (1.0 + letter_spacing) * scale_factor, False)], {"underline": False}))
            rows.append(([(words_str[-1], impact_font, accent, (1.4 + letter_spacing) * scale_factor, True)], {"underline": False}))
        else:
            rows.append(([(words_str[0], impact_font, accent, (1.4 + letter_spacing) * scale_factor, True)], {"underline": False}))

    elif style in {"modern_podcast", "kinetic_typography", "vox_editorial"}:
        fam = "DM Sans" if style == "vox_editorial" else (font_family if font_family in FONT_FAMILIES else "Inter")
        is_single_word = n_tok == 1
        if is_single_word:
            # Hero single-word caption: large, clean editorial punch centered cleanly without box
            tok = chunk_words[0]
            txt_raw = str(tok["word"]).strip()
            is_f = emph_flags[0]
            clean_alpha = re.sub(r"[^A-Za-z]+", "", txt_raw)
            if not has_dev and (is_f or style == "kinetic_typography" or txt_raw.endswith(("!", "?"))) and len(clean_alpha) <= 12:
                txt_disp = txt_raw.upper() if is_f or style == "kinetic_typography" else txt_raw
            else:
                txt_disp = txt_raw
            word_scale = 1.24 + (0.06 * (pop_eased - 0.5) if p < 0.99 else 0.0)
            use_serif_accent = style == "vox_editorial" and is_f and not has_dev
            f_use = load_editorial_font(
                secondary_font_family if use_serif_accent else fam,
                int(round(s_px * word_scale)),
                weight=700 if not use_serif_accent else 600,
                italic=use_serif_accent,
                devanagari=has_dev,
            )
            accent = (
                (220, 38, 38, 255)
                if style == "vox_editorial"
                else ((212, 244, 75, 255) if (style == "modern_podcast" and highlight_color.upper() in {"#FACC15", "#D9F99D"}) else hi_rgba)
            )
            if style == "vox_editorial":
                # Vox dark ink on paper card or warm yellow highlighter when highlighted
                col_use = (24, 24, 27, 255)
                rows.append(([(txt_disp, f_use, col_use, (1.0 + letter_spacing) * scale_factor, is_f)], {"underline": is_f, "underline_color": accent, "vox_paper": True, "vox_highlight": is_f}))
            else:
                col_use = accent if is_f else prim_rgba
                rows.append(([(txt_disp, f_use, col_use, (0.8 + letter_spacing) * scale_factor, is_f)], {"underline": style == "kinetic_typography" and is_f, "underline_color": accent}))
        else:
            # Multi-word phrase mode
            base_f = load_editorial_font(fam, int(round(s_px * 0.84)), weight=max(500, font_weight - 100), devanagari=has_dev)
            emph_f = load_editorial_font(fam, int(round(s_px * 1.04)), weight=min(800, font_weight + 100), devanagari=has_dev)
            accent = (220, 38, 38, 255) if style == "vox_editorial" else (
                (212, 244, 75, 255) if (style == "modern_podcast" and highlight_color.upper() in {"#FACC15", "#D9F99D"}) else hi_rgba
            )
            mid = max(1, (n_tok + 1) // 2) if n_tok >= 3 else (1 if n_tok == 2 else 0)
            ln1_toks = chunk_words[:mid] if mid > 0 else []
            ln2_toks = chunk_words[mid:] if mid > 0 else chunk_words
            if style == "vox_editorial":
                for row_toks in ([ln1_toks, ln2_toks] if ln1_toks else [ln2_toks]):
                    r_items = []
                    for w in row_toks:
                        is_f = w is chunk_words[-1] or _is_emphasis_token(str(w["word"]))
                        r_items.append((str(w["word"]), emph_f if is_f else base_f, (24, 24, 27, 255), (0.6 + letter_spacing) * scale_factor, is_f))
                    rows.append((r_items, {"underline": False, "vox_paper": True}))
            else:
                if ln1_toks:
                    toks_r1 = [
                        (
                            str(w["word"]),
                            base_f,
                            prim_rgba,
                            letter_spacing * scale_factor,
                            False,
                        )
                        for w in ln1_toks
                    ]
                    rows.append((toks_r1, {"underline": False}))
                ln2_has_emph = any(emph_flags[mid:])
                toks_r2 = []
                for j, w in enumerate(ln2_toks):
                    g_idx = mid + j
                    is_f = emph_flags[g_idx] or (j == len(ln2_toks) - 1 and not ln2_has_emph)
                    txt = str(w["word"]).upper() if (is_f and style == "modern_podcast" and not has_dev and len(ln2_toks) <= 2) else str(w["word"])
                    toks_r2.append((txt, emph_f if is_f else base_f, accent if is_f else prim_rgba, (1.2 + letter_spacing) * scale_factor, is_f))
                rows.append((toks_r2, {"underline": style == "kinetic_typography", "underline_color": accent}))

    else:
        # documentary, minimalist, gaming, emotional_storytelling, clean_caption, minimal_bar, karaoke_pill
        is_serif = style == "emotional_storytelling"
        fam = (
            secondary_font_family
            if is_serif
            else ("DM Sans" if style == "documentary" else ("Montserrat" if style == "gaming" else font_family))
        )
        weight_eff = 500 if style in {"documentary", "minimalist", "clean_caption", "emotional_storytelling"} else max(600, font_weight)
        fnt = load_editorial_font(fam, int(round(s_px * 0.88)), weight=weight_eff, italic=is_serif, devanagari=has_dev)
        emph_f = load_editorial_font(fam, int(round(s_px * 0.94)), weight=min(800, weight_eff + 100), italic=is_serif, devanagari=has_dev)

        # Wrap neatly into balanced lines <= max_line_w
        gap_w = max(6, int(round(13 * scale_factor)))
        cur_ln: list[tuple[str, Any, tuple[int, int, int, int], float, bool]] = []
        cur_w = 0
        for idx, w in enumerate(chunk_words):
            raw = str(w["word"])
            is_act = idx == active_word_idx
            is_f = emph_flags[idx] or (is_act and style == "karaoke_pill")
            tok_col = hi_rgba if (is_f and style in {"gaming", "emotional_storytelling", "karaoke_pill"}) else prim_rgba
            tok_f = emph_f if is_f else fnt
            tw, _ = measure_tracked_text(draw, raw, tok_f, letter_spacing=letter_spacing * scale_factor)
            if cur_ln and cur_w + gap_w + tw > max_line_w:
                rows.append((cur_ln, {"underline": False}))
                cur_ln = [(raw, tok_f, tok_col, letter_spacing * scale_factor, is_f)]
                cur_w = tw
            else:
                cur_w += tw + (gap_w if cur_ln else 0)
                cur_ln.append((raw, tok_f, tok_col, letter_spacing * scale_factor, is_f))
        if cur_ln:
            rows.append((cur_ln, {"underline": False}))

    # Measure layout for centered multi-line editorial stack
    word_gap = max(6, int(round(13 * scale_factor)))
    row_metrics: list[tuple[int, int, list[tuple[str, Any, tuple[int, int, int, int], float, bool, int, int]]]] = []
    stroke_w = max(1, int(round((2.5 if style in {"gaming", "streamer_reaction", "bold_pop"} else 0.0) * scale_factor)))
    for toks, meta in rows:
        measured_toks = []
        r_w = 0
        r_h = 0
        for ti, (t_txt, t_fnt, t_col, t_trk, t_focal) in enumerate(toks):
            tw, th = measure_tracked_text(draw, t_txt, t_fnt, letter_spacing=t_trk, stroke_width=stroke_w)
            measured_toks.append((t_txt, t_fnt, t_col, t_trk, t_focal, tw, th))
            r_w += tw + (word_gap if ti > 0 else 0)
            r_h = max(r_h, th)
        row_metrics.append((r_w, r_h, measured_toks))

    line_gap = max(6, int(round(s_px * max(0.10, (line_spacing - 1.0)) * 1.15)))
    total_h = sum(rm[1] for rm in row_metrics) + line_gap * max(0, len(row_metrics) - 1)
    max_actual_w = max((rm[0] for rm in row_metrics), default=100)

    # Adaptive contrast scrim or tactile Vox paper note backing when appropriate
    is_vox = style == "vox_editorial"
    needs_scrim = is_vox or style in {"minimal_bar", "gaming"} or (auto_contrast and bg_luminance >= 148.0 and len(chunk_words) > 1)
    if needs_scrim:
        pad_x = max(16, int(round((36 if is_vox else 32) * scale_factor)))
        pad_top = max(12, int(round((22 if is_vox else 20) * scale_factor)))
        # Account explicitly for glyph descenders (",", "y", "g", "p") below textbbox origin
        pad_bot = pad_top + max(8, int(round(s_px * 0.22)))
        bx0 = _centered_x(width, max_actual_w + pad_x * 2, safe_left, safe_right)
        bx1 = min(safe_right, bx0 + max_actual_w + pad_x * 2)
        y_base = max(4, (strip_h - total_h) // 2)
        by0 = max(2, y_base - pad_top)
        by1 = min(strip_h - 2, y_base + total_h + pad_bot)
        if is_vox:
            sh_o = max(4, int(round(6 * scale_factor)))
            draw.rounded_rectangle(
                [bx0 + sh_o, by0 + sh_o, bx1 + sh_o, by1 + sh_o],
                radius=max(4, int(round(8 * scale_factor))),
                fill=(10, 12, 16, 125),
            )
            draw.rounded_rectangle(
                [bx0, by0, bx1, by1],
                radius=max(4, int(round(6 * scale_factor))),
                fill=(244, 239, 230, 245),
                outline=(208, 198, 182, 255),
                width=max(1, int(round(1.5 * scale_factor))),
            )
        else:
            scrim_alpha = 185 if style == "minimal_bar" else (140 if style == "gaming" else min(135, int((bg_luminance - 120) * 1.25)))
            draw.rounded_rectangle(
                [bx0, by0, bx1, by1],
                radius=max(8, int(round(16 * scale_factor))),
                fill=(10, 12, 18, max(80, scrim_alpha)),
            )

    y_cur = max(4, (strip_h - total_h) // 2)
    shadow_off = (max(1, int(round(2.5 * scale_factor))), max(1, int(round(3.0 * scale_factor))))
    shadow_col = (4, 6, 10, 0 if is_vox else (175 if auto_contrast and bg_luminance > 120 else 135))

    for r_idx, (r_w, r_h, m_toks) in enumerate(row_metrics):
        meta = rows[r_idx][1]
        x_cur = _centered_x(width, r_w, safe_left, safe_right)
        row_x_start = x_cur
        ink_bottom = _row_ink_bottom(draw, m_toks, y_cur, stroke_w)
        for t_idx, (t_txt, t_fnt, t_col, t_trk, t_focal, tw, th) in enumerate(m_toks):
            if is_vox and t_focal:
                px = max(4, int(round(7 * scale_factor)))
                draw.rectangle(
                    [x_cur - px, y_cur - 2, x_cur + tw + px, ink_bottom + 2],
                    fill=(250, 204, 21, 185),
                )
            elif style == "karaoke_pill" and len(m_toks) > 1 and t_focal:
                px = max(4, int(round(8 * scale_factor)))
                draw.rounded_rectangle(
                    [x_cur - px, y_cur - 3, x_cur + tw + px, ink_bottom + 4],
                    radius=max(6, int(round(10 * scale_factor))),
                    fill=(15, 23, 42, 175),
                )
            draw_tracked_text(
                draw,
                (x_cur, y_cur),
                t_txt,
                t_fnt,
                t_col,
                letter_spacing=t_trk,
                stroke_width=stroke_w,
                stroke_fill=(8, 10, 16, 220),
                shadow_offset=shadow_off,
                shadow_fill=shadow_col,
            )
            x_cur += tw + word_gap
        if meta.get("underline"):
            _draw_tapered_underline(
                draw,
                row_x_start,
                row_x_start + r_w,
                ink_bottom + max(8, int(round(12 * scale_factor))),
                meta.get("underline_color", hi_rgba),
                progress=ease_out_cubic(min(1.0, p * 1.15)),
                scale=scale_factor,
            )
        y_cur += r_h + line_gap

    # Controlled directional onset motion blur only during initial entry (< 25% of animation ramp)
    if subtitle_animation in {"kinetic_pop", "fade_rise"} and 0.05 < p < 0.45:
        blur_r = max(0.4, (0.45 - p) * 2.2 * scale_factor)
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_r))

    img = _apply_alpha_scale(img, alpha_fade)
    return img, y_shift


def render_hook_overlay(
    width: int,
    height: int,
    hook_text: str,
    hook_style: str = "animated_headline",
    *,
    t_out: float,
    hook_duration_sec: float = 2.6,
    safe_left: int = 64,
    safe_right: int = 920,
    safe_top: int = 140,
    scale_factor: float = 1.0,
    font_family: str = "Inter",
    secondary_font_family: str = "Playfair Display",
    primary_color: str = "#FFFFFF",
    accent_color: str = "#EAB308",
    y_anchor_pct: float | None = None,
) -> Image.Image | None:
    """
    Render an on-screen opening hook headline or cinematic title card into the video frame
    for [0, hook_duration_sec] without colliding with top disclosure pills, faces, or subtitles.
    """
    text = (hook_text or "").strip()
    if not text or hook_style == "none" or t_out < 0 or t_out > hook_duration_sec:
        return None

    enter_dur = min(0.32, hook_duration_sec * 0.25)
    exit_dur = min(0.30, hook_duration_sec * 0.22)
    enter_p = ease_out_cubic(t_out / max(0.05, enter_dur))
    exit_p = ease_out_cubic((hook_duration_sec - t_out) / max(0.05, exit_dur))
    alpha = min(enter_p, exit_p)
    if alpha <= 0.02:
        return None

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    has_dev = contains_devanagari(text)
    max_w = max(int(round(300 * scale_factor)), safe_right - safe_left)

    raw_head_col = hex_to_rgba(primary_color, 255)
    # Never draw dark ink onto dark vignette / dark hook card backdrops
    if (raw_head_col[0] * 0.299 + raw_head_col[1] * 0.587 + raw_head_col[2] * 0.114) < 120.0:
        safe_head_col = (248, 245, 238, 255)
    else:
        safe_head_col = raw_head_col

    if hook_style == "title_card":
        # Smooth feathered top cinema vignette (never draws a hard rectangle edge across faces)
        grad_h = int(round(height * 0.30))
        grad_arr = np.zeros((grad_h, width, 4), dtype=np.uint8)
        fade_curve = np.linspace(1.0, 0.0, grad_h, dtype=np.float32) ** 1.65
        grad_arr[:, :, :3] = (8, 10, 14)
        grad_arr[:, :, 3] = np.clip(fade_curve[:, None] * (155.0 * alpha), 0, 255).astype(np.uint8)
        img.paste(Image.fromarray(grad_arr, mode="RGBA"), (0, 0))
        head_font = load_editorial_font(secondary_font_family, int(round(52 * scale_factor)), weight=600, italic=True, devanagari=has_dev)
        head_col = safe_head_col
        tracking = 0.4 * scale_factor
        stroke_w = 0
    elif hook_style == "streamer_impact":
        head_font = load_editorial_font("Montserrat" if not has_dev else "Inter", int(round(54 * scale_factor * (0.94 + 0.06 * enter_p))), weight=800, devanagari=has_dev)
        head_col = safe_head_col
        tracking = 1.0 * scale_factor
        stroke_w = max(1, int(round(2.5 * scale_factor)))
    elif hook_style == "typewriter_editorial":
        vis_chars = max(1, int(round(len(text) * min(1.0, t_out / max(0.25, hook_duration_sec * 0.55)))))
        text = text[:vis_chars]
        head_font = load_editorial_font(secondary_font_family, int(round(48 * scale_factor)), weight=600, italic=True, devanagari=has_dev)
        head_col = safe_head_col
        tracking = 0.2 * scale_factor
        stroke_w = 0
    else:
        head_font = load_editorial_font(font_family, int(round(52 * scale_factor)), weight=800, devanagari=has_dev)
        head_col = safe_head_col
        tracking = 0.8 * scale_factor
        stroke_w = max(1, int(round(1.5 * scale_factor)))

    words = text.split()
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        cand = " ".join([*cur, w])
        tw, _ = measure_tracked_text(draw, cand, head_font, letter_spacing=tracking, stroke_width=stroke_w)
        if cur and tw > max_w - int(round(48 * scale_factor)):
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))

    measured = [measure_tracked_text(draw, ln, head_font, letter_spacing=tracking, stroke_width=stroke_w) for ln in lines[:3]]
    ln_gap = max(8, int(round(14 * scale_factor)))
    total_h = sum(m[1] for m in measured) + ln_gap * max(0, len(measured) - 1)
    y_slide = int(round((1.0 - enter_p) * 12.0 * scale_factor))
    base_y = int(round(height * y_anchor_pct)) if y_anchor_pct is not None else (safe_top + int(round(28 * scale_factor)))
    y_cur = max(safe_top, min(int(round(height * 0.45)), base_y)) + y_slide
    acc_rgba = hex_to_rgba(accent_color, 240)

    if hook_style in {"animated_headline", "streamer_impact"}:
        block_w = max((m[0] for m in measured), default=200)
        pad_x = max(16, int(round(28 * scale_factor)))
        pad_top = max(10, int(round(14 * scale_factor)))
        pad_bot = max(16, int(round(22 * scale_factor)))
        bx0 = _centered_x(width, block_w + pad_x * 2, safe_left, safe_right)
        draw.rounded_rectangle(
            [bx0, y_cur - pad_top, bx0 + block_w + pad_x * 2, y_cur + total_h + pad_bot],
            radius=max(10, int(round(16 * scale_factor))),
            fill=(10, 14, 22, 150),
        )

    last_ink_bottom = float(y_cur)
    for ln, (tw, th) in zip(lines[:3], measured):
        lx = _centered_x(width, tw, safe_left, safe_right)
        try:
            bb = draw.textbbox((lx, y_cur), ln, font=head_font, stroke_width=stroke_w)
            last_ink_bottom = max(last_ink_bottom, float(bb[3]))
        except Exception:
            last_ink_bottom = max(last_ink_bottom, float(y_cur + th))
        draw_tracked_text(
            draw,
            (lx, y_cur),
            ln,
            head_font,
            head_col,
            letter_spacing=tracking,
            stroke_width=stroke_w,
            stroke_fill=(8, 10, 14, 220),
            shadow_offset=(max(1, int(round(2 * scale_factor))), max(1, int(round(3 * scale_factor)))),
            shadow_fill=(0, 0, 0, 165),
        )
        y_cur += th + ln_gap

    if hook_style in {"animated_headline", "typewriter_editorial", "title_card"} and measured:
        last_w = measured[-1][0]
        ux0 = _centered_x(width, last_w, safe_left, safe_right)
        _draw_tapered_underline(
            draw,
            ux0,
            ux0 + last_w,
            last_ink_bottom + max(8, int(round(12 * scale_factor))),
            acc_rgba,
            progress=enter_p,
            scale=scale_factor,
        )

    return _apply_alpha_scale(img, alpha)
