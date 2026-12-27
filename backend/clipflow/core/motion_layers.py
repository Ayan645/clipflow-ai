"""Bounded, local motion graphics driven by output clock seconds."""

from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from clipflow.core.graphics_timeline import EditorialEvent, MotionKeyframe, MotionTrack
from clipflow.core.typography import (
    draw_tracked_text,
    ease_out_cubic,
    load_editorial_font,
    measure_tracked_text,
)


@lru_cache(maxsize=6)
def headline_plate(text, width, height, left, right, bottom):
    """Lay out an editorial headline once at the target resolution."""
    scale = width / 1080
    font_size = round(90 * scale)
    font = load_editorial_font("Playfair Display", font_size, weight=700)
    while font_size > 14 and font.getlength(text) > right-left-16*scale:
        font_size -= max(1, round(4*scale))
        font = load_editorial_font("Playfair Display", font_size, weight=700)
    title = Image.new("RGBA", (width, height))
    bounds = font.getbbox(text, anchor="ls")
    baseline = min(round(height*.831), bottom-max(0,bounds[3])-round(8*scale))
    y = baseline + bounds[1]
    shadow = Image.new("L", title.size)
    ImageDraw.Draw(shadow).text((left,baseline+2), text, font=font, anchor="ls", fill=220, stroke_width=max(2,round(5*scale)))
    title.putalpha(shadow.filter(ImageFilter.GaussianBlur(max(1.5,6*scale))))
    draw = ImageDraw.Draw(title)
    draw.text((left,baseline), text, font=font, anchor="ls", fill=(252,246,230))
    rule_y = y - round(29*scale)
    draw.rectangle((left,rule_y,left+round(100*scale),rule_y+max(1,round(3*scale))),fill=(211,167,112))
    return title.crop((0, 0, width, bottom))


@lru_cache(maxsize=12)
def headline_event(text: str, duration: float) -> EditorialEvent:
    exit_time = min(.22, duration*.30)
    return EditorialEvent(
        kind="title", start=0, end=duration, decision=text, reason="Editorial opening label",
        motion=[
            MotionTrack(property="reveal", keys=[MotionKeyframe(time=0,value=.42),
                        MotionKeyframe(time=min(.24,duration*.5),value=1,easing="out_cubic")]),
            MotionTrack(property="opacity", keys=[MotionKeyframe(time=duration-exit_time,value=1),
                        MotionKeyframe(time=duration,value=0)]),
        ],
    )


def editorial_headline(text, time, duration, width, height, left, right, bottom):
    if not text or not 0 <= time < duration:
        return None
    plate = headline_plate(text,width,height,left,right,bottom)
    reveal, opacity = [track.at(time) for track in headline_event(text,duration).motion]
    visible = plate.crop((0, 0, round(left + (right - left) * reveal), plate.height))
    if opacity < 1:
        visible.putalpha(visible.getchannel("A").point(lambda alpha: round(alpha*opacity)))
    layer = Image.new("RGBA", (width, height))
    layer.paste(visible)
    return layer


def _track_value(event: EditorialEvent, prop: str, local_t: float, default: float) -> float:
    for track in event.motion:
        if track.property == prop:
            return float(track.at(local_t))
    return default


def _apply_layer_opacity(img: Image.Image, opacity: float) -> Image.Image:
    op = max(0.0, min(1.0, float(opacity)))
    if op >= 0.995:
        return img
    arr = np.array(img, dtype=np.uint8)
    arr[:, :, 3] = np.clip(arr[:, :, 3].astype(np.float32) * op, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def render_editorial_stage_header(
    event: EditorialEvent,
    t_out: float,
    width: int,
    height: int,
    *,
    safe_left: int | None = None,
    safe_right: int | None = None,
    safe_top: int | None = None,
    scale_factor: float | None = None,
) -> Image.Image | None:
    """Render top 19% editorial_stage margin header evaluated strictly at t_out - event.start + event.motion_offset."""
    if not (event.start <= t_out < event.end):
        return None
    local_t = t_out - event.start + event.motion_offset
    scale = (width / 1080.0) if scale_factor is None else float(scale_factor)
    s_left = round(72 * scale) if safe_left is None else int(safe_left)
    s_right = max(s_left + round(120 * scale), width - round(72 * scale)) if safe_right is None else int(safe_right)
    max_w = max(80, s_right - s_left)

    opacity = _track_value(event, "opacity", local_t, -1.0)
    if opacity < 0.0:
        enter_p = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.22))
        exit_p = ease_out_cubic(min(1.0, max(0.0, event.end - t_out) / 0.18))
        opacity = min(enter_p, exit_p)
    if opacity <= 0.01:
        return None

    reveal = _track_value(event, "reveal", local_t, -1.0)
    if reveal < 0.0:
        reveal = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.26))
    reveal = max(0.0, min(1.0, reveal))

    payload = event.payload or {}
    eyebrow = str(payload.get("eyebrow") or "CONTEXT").strip().upper()
    headline = str(payload.get("headline") or event.decision).strip()
    sublabel = str(payload.get("sublabel") or payload.get("term") or "").strip()
    term_offset = float(payload.get("term_offset_sec", payload.get("sharing_offset_sec", 0.0)))
    term_alpha = ease_out_cubic(min(1.0, max(0.0, local_t - term_offset) / 0.22)) if sublabel else 0.0

    top_floor = round(146 * scale) if safe_top is None else max(int(safe_top), round(140 * scale))
    band_bot = max(top_floor + round(96 * scale), round(height * 0.19) - round(16 * scale))

    eye_font = load_editorial_font("DM Sans", max(10, round(22 * scale)), weight=700)
    head_sz = max(16, round(76 * scale))
    sub_sz = max(13, round(52 * scale))
    head_font = load_editorial_font("Playfair Display", head_sz, weight=700)
    sub_font = load_editorial_font("Playfair Display", sub_sz, weight=600, italic=True)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    sub_disp = f"  /  {sublabel}" if sublabel else ""
    while head_sz > max(14, round(28 * scale)):
        hw, _ = measure_tracked_text(draw, headline, head_font)
        sw = measure_tracked_text(draw, sub_disp, sub_font)[0] if sub_disp else 0
        if hw + sw <= max_w:
            break
        head_sz = max(14, round(head_sz * 0.88))
        sub_sz = max(12, round(sub_sz * 0.88))
        head_font = load_editorial_font("Playfair Display", head_sz, weight=700)
        sub_font = load_editorial_font("Playfair Display", sub_sz, weight=600, italic=True)

    eye_y = top_floor
    draw_tracked_text(
        draw,
        (s_left, eye_y),
        eyebrow,
        eye_font,
        (200, 184, 154, 240),
        letter_spacing=3.0 * scale,
    )

    cap_h = max(14, -head_font.getbbox("H", anchor="ls")[1])
    base_y = min(band_bot - round(20 * scale), eye_y + round(36 * scale) + cap_h)
    draw.text((s_left, base_y), headline, font=head_font, fill=(250, 247, 240, 255), anchor="ls")
    if sub_disp and term_alpha > 0.02:
        hw = measure_tracked_text(draw, headline, head_font)[0]
        draw.text(
            (s_left + hw, base_y),
            sub_disp,
            font=sub_font,
            fill=(200, 184, 154, round(245 * term_alpha)),
            anchor="ls",
        )

    rule_y = min(band_bot - round(2 * scale), base_y + round(18 * scale))
    rule_h = max(1, round(2 * scale))
    rule_w = round(max_w * reveal)
    if rule_w > 0:
        draw.rectangle((s_left, rule_y, s_left + rule_w, rule_y + rule_h), fill=(200, 184, 154, 215))

    return _apply_layer_opacity(img, opacity)


def render_analytical_ledger(
    event: EditorialEvent,
    t_out: float,
    width: int,
    height: int,
    *,
    safe_left: int | None = None,
    safe_right: int | None = None,
    protected_bottom: int = 0,
    scale_factor: float | None = None,
) -> Image.Image | None:
    """Render bottom 30% word-synced multi-node ledger respecting protected_bottom and y=0.740 caption lane."""
    if not (event.start <= t_out < event.end):
        return None
    local_t = t_out - event.start + event.motion_offset
    scale = (width / 1080.0) if scale_factor is None else float(scale_factor)
    s_left = round(72 * scale) if safe_left is None else int(safe_left)
    s_right = max(s_left + round(140 * scale), width - round(72 * scale)) if safe_right is None else int(safe_right)

    opacity = _track_value(event, "opacity", local_t, -1.0)
    if opacity < 0.0:
        enter_p = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.18))
        exit_p = ease_out_cubic(min(1.0, max(0.0, event.end - t_out) / 0.16))
        opacity = min(enter_p, exit_p)
    if opacity <= 0.01:
        return None

    y_bot = min(round(0.860 * height), height - max(0, int(protected_bottom)) - round(10 * scale))
    y_top = max(round(0.778 * height), y_bot - round(130 * scale))
    if y_bot - y_top < round(54 * scale):
        return None

    payload = event.payload or {}
    raw_nodes = list(payload.get("nodes") or [])[:3]
    if not raw_nodes:
        raw_nodes = [{"label": event.decision, "offset": 0.0}]

    n_nodes = len(raw_nodes)
    gutter = round(24 * scale)
    avail_w = max(80, s_right - s_left)
    col_w = max(60, (avail_w - gutter * (n_nodes - 1)) // n_nodes)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    title_sz = max(12, round(28 * scale))
    sub_sz = max(10, round(20 * scale))
    rule_h = max(1, round(2 * scale))
    anchor_base = event.start - event.motion_offset

    # Older/authored ledgers deliberately preview their nodes. Only newly planned
    # speech-linked ledgers carry explicit proof of when each text run is ready.
    timed_text = payload.get("pattern") in ("parallel_clauses", "temporal_milestones")

    def text_alpha(node, key, node_on, active_alpha):
        if not timed_text or not isinstance(node, dict) or key not in node:
            return active_alpha
        ready = node[key]
        if (isinstance(ready, bool) or not isinstance(ready, (int, float))
                or not 0 <= ready < local_t):
            return 0.0
        elapsed = max(0.0, local_t - max(ready, node_on))
        return active_alpha * ease_out_cubic(min(1.0, elapsed / 0.14))

    for idx, node in enumerate(raw_nodes):
        if isinstance(node, dict):
            label = str(node.get("label") or node.get("text") or "").strip()
            sublabel = str(node.get("sublabel") or "").strip()
            if "offset" in node:
                n_on = float(node["offset"])
            elif "start" in node:
                n_on = float(node["start"]) - anchor_base
            else:
                n_on = idx * 0.45
        else:
            label = str(node).strip()
            sublabel = ""
            n_on = idx * 0.45
        if not label:
            continue

        act_p = ease_out_cubic(min(1.0, max(0.0, (local_t - n_on) / 0.14)))
        node_alpha = 0.25 + 0.75 * act_p

        nx0 = s_left + idx * (col_w + gutter)
        ny_rule = y_top + round(8 * scale)
        # Subtle base rule + highlighted champagne progress rule
        draw.rectangle((nx0, ny_rule, nx0 + col_w, ny_rule + rule_h), fill=(200, 184, 154, 58))
        hi_w = round(col_w * act_p)
        if hi_w > 0:
            draw.rectangle((nx0, ny_rule, nx0 + hi_w, ny_rule + rule_h), fill=(200, 184, 154, round(235 * node_alpha)))

        f_sz = title_sz
        font = load_editorial_font("DM Sans", f_sz, weight=700)
        while f_sz > max(10, round(16 * scale)) and measure_tracked_text(draw, label, font)[0] > col_w:
            f_sz = max(10, round(f_sz * 0.88))
            font = load_editorial_font("DM Sans", f_sz, weight=700)
        label_alpha = text_alpha(node, "label_ready_offset", n_on, node_alpha)
        if label_alpha > 0:
            draw.text(
                (nx0, ny_rule + round(14 * scale)),
                label,
                font=font,
                fill=(250, 247, 240, round(255 * label_alpha)),
            )
        sub_alpha = text_alpha(node, "sublabel_ready_offset", n_on, node_alpha)
        if sublabel and sub_alpha > 0:
            s_font = load_editorial_font("DM Sans", sub_sz, weight=500)
            draw.text(
                (nx0, ny_rule + round(18 * scale) + f_sz + round(4 * scale)),
                sublabel,
                font=s_font,
                fill=(200, 184, 154, round(230 * sub_alpha)),
            )

    return _apply_layer_opacity(img, opacity)


def render_numeric_counter_strip(
    event: EditorialEvent,
    t_out: float,
    width: int,
    height: int,
    *,
    variant: str = "minimal",
    safe_left: int | None = None,
    safe_right: int | None = None,
    safe_bottom: int = 420,
    protected_bottom: int = 0,
    scale_factor: float | None = None,
) -> Image.Image | None:
    """Render minimal numeric offer strip (Version A) or ticking counter ledger (Version C)."""
    if not (event.start <= t_out < event.end):
        return None
    local_t = t_out - event.start + event.motion_offset
    scale = (width / 1080.0) if scale_factor is None else float(scale_factor)
    s_left = round(72 * scale) if safe_left is None else int(safe_left)
    s_right = max(s_left + round(140 * scale), width - round(72 * scale)) if safe_right is None else int(safe_right)
    max_w = max(80, s_right - s_left)

    opacity = _track_value(event, "opacity", local_t, -1.0)
    if opacity < 0.0:
        enter_p = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.18))
        exit_p = ease_out_cubic(min(1.0, max(0.0, event.end - t_out) / 0.16))
        opacity = min(enter_p, exit_p)
    if opacity <= 0.01:
        return None

    reveal = _track_value(event, "reveal", local_t, -1.0)
    if reveal < 0.0:
        reveal = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.20))
    reveal = max(0.0, min(1.0, reveal))

    payload = event.payload or {}
    eff_variant = str(payload.get("variant") or variant)
    eyebrow = str(payload.get("eyebrow") or "KEY FIGURES").strip().upper()
    headline = str(payload.get("headline") or event.decision).strip()
    sublabel = str(payload.get("sublabel") or "").strip()

    y_bot = min(round(0.858 * height), height - max(0, int(protected_bottom)) - round(10 * scale))
    y_top = max(round(0.768 * height), y_bot - round(128 * scale))
    if y_bot - y_top < round(62 * scale):
        return None

    if eff_variant == "counter" and payload.get("numeric_value") is not None:
        count_p = ease_out_cubic(min(1.0, max(0.0, local_t) / 0.60))
        target_val = float(payload["numeric_value"])
        cur_val = target_val * count_p
        prefix = str(payload.get("prefix") or "")
        suffix = str(payload.get("suffix") or "")
        decimals = int(payload.get("decimals", 0))
        val_str = f"{int(round(cur_val))}" if decimals <= 0 else f"{cur_val:.{decimals}f}"
        headline = f"{prefix}{val_str}{suffix}"

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    if eff_variant == "minimal":
        draw.rounded_rectangle(
            (s_left, y_top, s_right, y_bot),
            radius=max(4, round(8 * scale)),
            fill=(18, 21, 25, 199),
        )
        accent_w = round(max_w * reveal)
        if accent_w > 0:
            draw.rectangle((s_left, y_top, s_left + accent_w, y_top + max(1, round(2 * scale))), fill=(200, 184, 154, 240))
        pad_x = round(24 * scale)
        eye_font = load_editorial_font("Inter", max(10, round(22 * scale)), weight=600)
        draw_tracked_text(
            draw,
            (s_left + pad_x, y_top + round(16 * scale)),
            eyebrow,
            eye_font,
            (200, 184, 154, 245),
            letter_spacing=2.5 * scale,
        )
        disp = f"{headline}  ·  {sublabel}" if sublabel else headline
        val_sz = max(16, round(54 * scale))
        val_font = load_editorial_font("Inter", val_sz, weight=700)
        while val_sz > max(14, round(22 * scale)) and measure_tracked_text(draw, disp, val_font)[0] > max_w - pad_x * 2:
            val_sz = max(14, round(val_sz * 0.88))
            val_font = load_editorial_font("Inter", val_sz, weight=700)
        draw.text(
            (s_left + pad_x, y_bot - round(18 * scale)),
            disp,
            font=val_font,
            fill=(248, 246, 240, 255),
            anchor="ls",
        )
    else:
        disp = f"{headline}  ·  {sublabel}" if sublabel else headline
        val_sz = max(18, round(60 * scale))
        val_font = load_editorial_font("Playfair Display", val_sz, weight=700)
        while val_sz > max(14, round(24 * scale)) and measure_tracked_text(draw, disp, val_font)[0] > max_w:
            val_sz = max(14, round(val_sz * 0.88))
            val_font = load_editorial_font("Playfair Display", val_sz, weight=700)
        eye_font = load_editorial_font("Manrope", max(10, round(20 * scale)), weight=700)
        draw_tracked_text(
            draw,
            (s_left, y_top + round(8 * scale)),
            eyebrow,
            eye_font,
            (200, 184, 154, 235),
            letter_spacing=2.4 * scale,
        )
        base_y = y_bot - round(14 * scale)
        draw.text((s_left, base_y), disp, font=val_font, fill=(250, 248, 242, 255), anchor="ls")
        rule_w = round(max_w * reveal)
        if rule_w > 0:
            draw.rectangle(
                (s_left, y_bot - round(4 * scale), s_left + rule_w, y_bot - round(2 * scale)),
                fill=(250, 248, 242, 230),
            )

    return _apply_layer_opacity(img, opacity)


def apply_mask_wipe(
    prev_frame: np.ndarray,
    next_frame: np.ndarray,
    progress_or_event: float | EditorialEvent,
    direction: str = "vertical",
    *,
    t_out: float | None = None,
) -> np.ndarray:
    """Crisp clip-mask wipe transition driven by float progress or EditorialEvent wipe MotionTrack."""
    if isinstance(progress_or_event, EditorialEvent):
        ev = progress_or_event
        eval_t = ev.start if t_out is None else float(t_out)
        local_t = eval_t - ev.start + ev.motion_offset
        p = _track_value(ev, "wipe", local_t, -1.0)
        if p < 0.0:
            p = _track_value(ev, "reveal", local_t, -1.0)
        if p < 0.0:
            dur = max(0.05, ev.end - ev.start)
            p = ease_out_cubic(min(1.0, max(0.0, local_t) / dur))
        direction = str((ev.payload or {}).get("wipe_direction", direction))
    else:
        p = float(progress_or_event)

    p = max(0.0, min(1.0, p))
    if p <= 0.0:
        return prev_frame.copy()
    if p >= 1.0:
        return next_frame.copy()

    h, w = prev_frame.shape[:2]
    feather = 3.0
    if direction == "horizontal":
        pos = p * w
        xs = np.arange(w, dtype=np.float32)[None, :]
        alpha = np.clip((pos - xs) / feather + 0.5, 0.0, 1.0)[:, :, None]
    else:
        pos = p * h
        ys = np.arange(h, dtype=np.float32)[:, None]
        alpha = np.clip((pos - ys) / feather + 0.5, 0.0, 1.0)[:, :, None]

    out = prev_frame.astype(np.float32) * (1.0 - alpha) + next_frame.astype(np.float32) * alpha
    return np.clip(out, 0, 255).astype(np.uint8)
