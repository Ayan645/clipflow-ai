"""An authored two-view composition and active-content bounds detection for widescreen framing."""

from typing import Sequence

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator


def detect_letterbox_bounds(
    frames: Sequence[np.ndarray],
    *,
    bar_mean_thresh: float = 10.5,
    bar_p95_thresh: float = 20.0,
    min_bar_frac: float = 0.035,
    min_active_frac: float = 0.52,
) -> tuple[float, float] | None:
    """Detect consistent horizontal cinema letterbox bars across sampled BGR frames.

    Returns normalized ``(top_pct, bot_pct)`` of the active picture band when at least
    65% of non-blank frames exhibit clean dark top and bottom bars, else ``None``.
    """
    non_blank = 0
    detected: list[tuple[float, float]] = []

    for frame in frames:
        if frame is None or frame.ndim != 3:
            continue
        h, w = frame.shape[:2]
        if h < 32 or w < 32:
            continue
        x0 = max(0, w // 10)
        x1 = min(w, w - w // 10)
        if x1 <= x0:
            x0, x1 = 0, w
        gray = frame[:, x0:x1].mean(axis=2)
        mid = gray[int(h * 0.30) : max(int(h * 0.30) + 1, int(h * 0.70))]
        if float(gray.mean()) < 12.0 or float(mid.mean()) < 18.0 or float(gray.std()) < 8.0:
            continue
        non_blank += 1

        row_mean = gray.mean(axis=1)
        row_p95 = np.percentile(gray, 95, axis=1)
        max_top = int(h * 0.25)
        min_bot = int(h * 0.75)

        top_px = 0
        while top_px < max_top and row_mean[top_px] <= bar_mean_thresh and row_p95[top_px] <= bar_p95_thresh:
            top_px += 1

        bot_px = h
        while bot_px > min_bot and row_mean[bot_px - 1] <= bar_mean_thresh and row_p95[bot_px - 1] <= bar_p95_thresh:
            bot_px -= 1

        if top_px >= min_bar_frac * h and (h - bot_px) >= min_bar_frac * h and (bot_px - top_px) >= min_active_frac * h:
            detected.append((top_px / h, bot_px / h))

    if non_blank == 0:
        return None
    min_required = max(1, int(np.ceil(non_blank * 0.65)))
    if len(detected) < min_required:
        return None

    top_pct = float(np.median([t for t, _ in detected]))
    bot_pct = float(np.median([b for _, b in detected]))
    if (bot_pct - top_pct) < min_active_frac:
        return None
    return (round(top_pct, 4), round(bot_pct, 4))


def frame_matches_letterbox(
    frame: np.ndarray,
    top_pct: float,
    bot_pct: float,
    *,
    mean_thresh: float = 18.0,
) -> bool:
    """Confirm per-frame that the top and bottom letterbox bands are dark (preserves full-bleed cuts)."""
    if frame is None or frame.ndim != 3:
        return False
    h, w = frame.shape[:2]
    top_px = int(round(h * top_pct))
    bot_px = int(round(h * bot_pct))
    if top_px < 2 or (h - bot_px) < 2 or (bot_px - top_px) < int(h * 0.50):
        return False
    x0 = max(0, w // 10)
    x1 = min(w, w - w // 10)
    if x1 <= x0:
        x0, x1 = 0, w
    top_mean = float(frame[:top_px, x0:x1].mean())
    bot_mean = float(frame[bot_px:, x0:x1].mean())
    return top_mean <= mean_thresh and bot_mean <= mean_thresh


def resolve_active_vertical_bounds(
    frame: np.ndarray,
    letterbox_bounds: tuple[float, float] | None,
    *,
    crop_bottom_limit: float = 1.0,
) -> tuple[int, int]:
    """Return active ``(y_top, y_bot)`` pixel bounds respecting both campaign bottom banners and letterbox bars."""
    h = frame.shape[0]
    usable_h = max(int(h * 0.65), min(h, int(round(h * crop_bottom_limit))))
    if letterbox_bounds is None:
        return 0, usable_h
    top_pct, bot_pct = letterbox_bounds
    if not frame_matches_letterbox(frame, top_pct, bot_pct):
        return 0, usable_h
    y_top = max(0, min(usable_h - 4, int(round(h * top_pct))))
    y_bot = min(usable_h, max(y_top + max(2, int(h * 0.50)), int(round(h * bot_pct))))
    if y_bot <= y_top:
        return 0, usable_h
    return y_top, y_bot


def detect_corner_pip_and_screen_mode(
    frames: Sequence[np.ndarray],
    corner_boxes: Sequence[tuple[float, float, float, float]],
) -> dict[str, object]:
    """Confirm whether corner face detections belong to a PiP overlay and classify screen motion.

    Returns a dict with:
      - ``is_pip``: True when sampled frames show a straight axis-aligned PiP inset boundary.
      - ``pip_rect``: Optional ``(x0, y0, x1, y1)`` normalized rectangle for the webcam PiP.
      - ``screen_mode``: ``"fit_screen"`` for slides/screen recordings or ``"fill_center"`` for motion video.
    """
    valid_frames = [f for f in frames if f is not None and f.ndim == 3 and min(f.shape[:2]) >= 48]
    if len(valid_frames) < 2 or not corner_boxes:
        return {"is_pip": False, "pip_rect": None, "screen_mode": "fill_center"}

    cx = float(np.median([b[0] for b in corner_boxes]))
    cy = float(np.median([b[1] for b in corner_boxes]))
    fw = max(0.04, float(np.median([b[2] for b in corner_boxes])))
    fh = max(0.05, float(np.median([b[3] for b in corner_boxes])))
    is_right = cx > 0.5
    is_bottom = cy > 0.5

    x_edges: list[float] = []
    y_edges: list[float] = []
    confirmed = 0

    for frame in valid_frames:
        h, w = frame.shape[:2]
        gray = frame.mean(axis=2)

        qx0 = int(round((max(0.50, cx - fw * 2.4) if is_right else 0.0) * w))
        qx1 = int(round((1.0 if is_right else min(0.50, cx + fw * 2.4)) * w))
        qy0 = int(round((max(0.45, cy - fh * 2.4) if is_bottom else 0.0) * h))
        qy1 = int(round((1.0 if is_bottom else min(0.55, cy + fh * 2.4)) * h))

        found_edge = False
        # Horizontal PiP boundary (below top-corner face, or above bottom-corner face)
        if not is_bottom:
            ry0 = max(1, int(round((cy + fh * 0.52) * h)))
            ry1 = min(h - 1, qy1)
        else:
            ry0 = max(1, qy0)
            ry1 = min(h - 1, int(round((cy - fh * 0.52) * h)))
        if ry1 > ry0 + 2 and qx1 > qx0 + 8:
            # Restrict horizontal edge scan to the quadrant around the face
            hx0 = int(round((max(0.55, cx - fw * 1.6) if is_right else 0.0) * w))
            hx1 = int(round((1.0 if is_right else min(0.45, cx + fw * 1.6)) * w))
            if hx1 > hx0 + 8:
                band = gray[ry0 - 1 : ry1 + 1, hx0:hx1]
                diffs = np.abs(np.diff(band, axis=0))
                row_means = diffs.mean(axis=1)
                best_i = int(np.argmax(row_means))
                peak = float(row_means[best_i])
                med = float(np.median(row_means))
                coverage = float(np.mean(diffs[best_i] >= 10.0))
                if peak >= 12.0 and peak >= 3.0 * (med + 0.5) and coverage >= 0.55:
                    y_edges.append((ry0 + best_i) / h)
                    found_edge = True

        # Vertical PiP boundary (inboard of corner face)
        if is_right:
            vx0 = max(1, qx0)
            vx1 = min(w - 1, int(round((cx - fw * 0.52) * w)))
        else:
            vx0 = max(1, int(round((cx + fw * 0.52) * w)))
            vx1 = min(w - 1, qx1)
        vy0 = int(round((max(0.55, cy - fh * 1.6) if is_bottom else 0.0) * h))
        vy1 = int(round((1.0 if is_bottom else min(0.45, cy + fh * 1.6)) * h))
        if vx1 > vx0 + 2 and vy1 > vy0 + 8:
            band = gray[vy0:vy1, vx0 - 1 : vx1 + 1]
            diffs = np.abs(np.diff(band, axis=1))
            col_means = diffs.mean(axis=0)
            best_j = int(np.argmax(col_means))
            peak = float(col_means[best_j])
            med = float(np.median(col_means))
            coverage = float(np.mean(diffs[:, best_j] >= 10.0))
            if peak >= 12.0 and peak >= 3.0 * (med + 0.5) and coverage >= 0.55:
                x_edges.append((vx0 + best_j) / w)
                found_edge = True

        if found_edge:
            confirmed += 1

    is_pip = confirmed >= max(2, int(np.ceil(len(valid_frames) * 0.45)))
    if not is_pip:
        return {"is_pip": False, "pip_rect": None, "screen_mode": "fill_center"}

    px0 = float(np.median(x_edges)) if (is_right and x_edges) else (0.0 if not is_right else max(0.55, cx - fw * 1.65))
    px1 = 1.0 if is_right else (float(np.median(x_edges)) if x_edges else min(0.45, cx + fw * 1.65))
    py0 = 0.0 if not is_bottom else (float(np.median(y_edges)) if y_edges else max(0.55, cy - fh * 1.65))
    py1 = float(np.median(y_edges)) if (not is_bottom and y_edges) else (1.0 if is_bottom else min(0.45, cy + fh * 1.65))
    pip_rect = (round(px0, 4), round(py0, 4), round(px1, 4), round(py1, 4))

    # Measure background screen motion outside the PiP rectangle
    pair_medians: list[float] = []
    pair_means: list[float] = []
    prev_gray: np.ndarray | None = None
    mask: np.ndarray | None = None
    for frame in valid_frames:
        gray = frame.mean(axis=2)
        if prev_gray is not None and prev_gray.shape == gray.shape:
            if mask is None:
                mh, mw = gray.shape
                mask = np.ones((mh, mw), dtype=bool)
                mask[
                    max(0, int(py0 * mh)) : min(mh, int(np.ceil(py1 * mh))),
                    max(0, int(px0 * mw)) : min(mw, int(np.ceil(px1 * mw))),
                ] = False
            diff = np.abs(gray - prev_gray)[mask]
            if diff.size:
                pair_medians.append(float(np.median(diff)))
                pair_means.append(float(np.mean(diff)))
        prev_gray = gray

    is_static_screen = (
        bool(pair_medians)
        and float(np.median(pair_medians)) <= 2.2
        and float(np.mean(pair_means)) <= 9.0
    )
    return {
        "is_pip": True,
        "pip_rect": pip_rect,
        "screen_mode": "fit_screen" if is_static_screen else "fill_center",
    }


def is_wide_graphic_slate(
    frame: np.ndarray,
    letterbox_bounds: tuple[float, float] | None = None,
    *,
    crop_bottom_limit: float = 1.0,
) -> bool:
    """Return True when a widescreen active frame is a wide title/graphic slate extending past 9:16 center."""
    if frame is None or frame.ndim != 3:
        return False
    y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds, crop_bottom_limit=crop_bottom_limit)
    act = frame[y_top:y_bot]
    ah, aw = act.shape[:2]
    if min(ah, aw) < 48 or aw < ah * 1.45:
        return False
    if aw > 320:
        scale = 320.0 / aw
        act = cv2.resize(act, (320, max(2, int(round(ah * scale)))), interpolation=cv2.INTER_AREA)
        ah, aw = act.shape[:2]

    crop_w = int(round(ah * 9.0 / 16.0))
    x0 = (aw - crop_w) // 2
    x1 = x0 + crop_w
    border_w = max(4, int(round(aw * 0.08)))
    if x0 < max(8, border_w) or (aw - x1) < max(8, border_w):
        return False

    vmax = act.max(axis=2)
    border = np.concatenate([vmax[:, :border_w].ravel(), vmax[:, aw - border_w :].ravel()])
    if float(np.std(border)) > 20.0:
        return False

    is_dark_slate = float(np.mean(border < 36)) >= 0.86 and float(np.mean(vmax < 36)) >= 0.52
    is_light_slate = float(np.mean(border > 200)) >= 0.86 and float(np.mean(vmax > 200)) >= 0.52
    if not (is_dark_slate or is_light_slate):
        return False

    edge_src = cv2.cvtColor(act, cv2.COLOR_BGR2GRAY) if is_light_slate else vmax
    edges = cv2.Canny(edge_src, 70, 160)
    my0, my1 = int(ah * 0.15), int(ah * 0.85)
    wing_pad = max(2, int(round(x0 * 0.15)))
    c_edge = float(np.mean(edges[my0:my1, x0:x1] > 0))
    l_edge = float(np.mean(edges[my0:my1, wing_pad:x0] > 0))
    r_edge = float(np.mean(edges[my0:my1, x1 : aw - wing_pad] > 0))
    return c_edge >= 0.015 and (l_edge >= 0.008 or r_edge >= 0.008)


def compose_wide_fit_frame(
    frame: np.ndarray,
    target_w: int,
    target_h: int,
    *,
    crop_bottom_limit: float = 1.0,
    letterbox_bounds: tuple[float, float] | None = None,
    backdrop_gain: float = 0.28,
    draw_hairline: bool = False,
) -> np.ndarray:
    """Fit the full active widescreen picture cleanly into 9:16 over a dark blurred backdrop."""
    src_w = frame.shape[1]
    y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds, crop_bottom_limit=crop_bottom_limit)
    clean_frame = frame[y_top:y_bot, :]
    usable_h = max(2, clean_frame.shape[0])

    bg_scale = max(target_w / max(1, src_w), target_h / max(1, usable_h))
    bg_w = max(target_w, int(round(src_w * bg_scale)))
    bg_h = max(target_h, int(round(usable_h * bg_scale)))
    bg_resized = cv2.resize(clean_frame, (bg_w, bg_h), interpolation=cv2.INTER_LINEAR)
    x0 = max(0, (bg_w - target_w) // 2)
    y0 = max(0, (bg_h - target_h) // 2)
    backdrop = cv2.GaussianBlur(bg_resized[y0 : y0 + target_h, x0 : x0 + target_w], (0, 0), sigmaX=18.0)
    backdrop = (backdrop.astype(np.float32) * backdrop_gain).clip(0, 255).astype(np.uint8)

    fg_h = min(target_h, max(2, int(round(target_w * usable_h / max(1, src_w)))))
    fg = cv2.resize(clean_frame, (target_w, fg_h), interpolation=cv2.INTER_LINEAR)
    py = max(0, min(target_h - fg.shape[0], int(round((target_h - fg.shape[0]) * 0.42))))
    backdrop[py : py + fg.shape[0], :target_w] = fg
    if draw_hairline:
        cv2.line(backdrop, (0, py), (target_w, py), (42, 46, 56), 2)
        cv2.line(backdrop, (0, min(target_h - 1, py + fg.shape[0])), (target_w, min(target_h - 1, py + fg.shape[0])), (42, 46, 56), 2)
    return backdrop


def detect_pillarboxed_insert_bounds(
    frame: np.ndarray,
    letterbox_bounds: tuple[float, float] | None = None,
    *,
    crop_bottom_limit: float = 1.0,
) -> tuple[int, int] | None:
    """Detect a 4:3/portrait poster or graphic insert flanked by symmetric blurred pillarbox wings.

    Returns ``(x0_px, x1_px)`` bounds of the active central card in source pixels, or ``None``.
    """
    if frame is None or frame.ndim != 3:
        return None
    y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds, crop_bottom_limit=crop_bottom_limit)
    act = frame[y_top:y_bot]
    ah, aw = act.shape[:2]
    src_w = frame.shape[1]
    if min(ah, aw) < 48 or aw < ah * 1.45:
        return None

    scale = min(1.0, 320.0 / aw)
    small = cv2.resize(act, (320, max(2, int(round(ah * scale)))), interpolation=cv2.INTER_AREA) if scale < 1.0 else act
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 60, 150)

    outer_w = max(8, int(round(sw * 0.22)))
    mid_x0, mid_x1 = int(round(sw * 0.35)), int(round(sw * 0.65))
    outer_left_e = float(np.mean(edges[:, :outer_w] > 0))
    outer_right_e = float(np.mean(edges[:, sw - outer_w :] > 0))
    mid_e = float(np.mean(edges[:, mid_x0:mid_x1] > 0))
    if (
        max(outer_left_e, outer_right_e) > 0.012
        or mid_e < max(0.020, 6.0 * max(outer_left_e, outer_right_e))
    ):
        return None

    col_diff = np.abs(np.diff(gray.astype(np.float32), axis=1)).mean(axis=0)
    med_diff = float(np.median(col_diff))

    l_lo, l_hi = max(8, int(round(sw * 0.14))), int(round(sw * 0.42))
    r_lo, r_hi = int(round(sw * 0.58)), min(sw - 8, int(round(sw * 0.86)))
    if l_hi <= l_lo + 4 or r_hi <= r_lo + 4:
        return None

    min_seam = max(10.0, 6.0 * med_diff)
    lx = next(
        (
            x
            for x in range(l_lo + 1, l_hi - 1)
            if col_diff[x] >= min_seam and col_diff[x] >= col_diff[x - 1] and col_diff[x] >= col_diff[x + 1]
        ),
        l_lo + int(np.argmax(col_diff[l_lo:l_hi])),
    )
    rx = next(
        (
            x
            for x in range(r_hi - 2, r_lo, -1)
            if col_diff[x] >= min_seam and col_diff[x] >= col_diff[x - 1] and col_diff[x] >= col_diff[x + 1]
        ),
        r_lo + int(np.argmax(col_diff[r_lo:r_hi])),
    )
    if float(col_diff[lx]) < min_seam or float(col_diff[rx]) < min_seam:
        return None

    card_w = rx - lx
    if card_w < sw * 0.22 or card_w > sw * 0.68:
        return None
    if abs(((lx + 1) / sw + (rx + 1) / sw) - 1.0) > 0.06:
        return None

    margin = max(4, int(round(sw * 0.02)))
    wing_l_e = float(np.mean(edges[:, : max(4, lx - margin)] > 0))
    wing_r_e = float(np.mean(edges[:, min(sw - 4, rx + margin) :] > 0))
    if max(wing_l_e, wing_r_e) > 0.012 or mid_e < 6.0 * max(0.001, max(wing_l_e, wing_r_e)):
        return None

    x0_px = max(0, min(src_w - 4, int(round((lx + 1) * src_w / sw))))
    x1_px = min(src_w, max(x0_px + 4, int(round((rx + 1) * src_w / sw))))
    return (x0_px, x1_px)


def compose_pillarbox_fit_frame(
    frame: np.ndarray,
    x0: int,
    x1: int,
    target_w: int,
    target_h: int,
    *,
    crop_bottom_limit: float = 1.0,
    letterbox_bounds: tuple[float, float] | None = None,
    backdrop_gain: float = 0.14,
) -> np.ndarray:
    """Fit a cropped pillarboxed card/poster cleanly inside 9:16 over a subdued dark matte."""
    y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds, crop_bottom_limit=crop_bottom_limit)
    src_w = frame.shape[1]
    cx0 = max(0, min(src_w - 4, int(x0)))
    cx1 = min(src_w, max(cx0 + 4, int(x1)))
    card = frame[y_top:y_bot, cx0:cx1]
    ch, cw = max(2, card.shape[0]), max(2, card.shape[1])

    bg_scale = max(target_w / cw, target_h / ch)
    bg_w = max(target_w, int(round(cw * bg_scale)))
    bg_h = max(target_h, int(round(ch * bg_scale)))
    bg_resized = cv2.resize(card, (bg_w, bg_h), interpolation=cv2.INTER_LINEAR)
    bx0 = max(0, (bg_w - target_w) // 2)
    by0 = max(0, (bg_h - target_h) // 2)
    backdrop = cv2.GaussianBlur(bg_resized[by0 : by0 + target_h, bx0 : bx0 + target_w], (0, 0), sigmaX=18.0)
    backdrop = (backdrop.astype(np.float32) * backdrop_gain).clip(0, 255).astype(np.uint8)

    fg_scale = min(target_w / cw, target_h / ch)
    fg_w = min(target_w, max(2, int(round(cw * fg_scale))))
    fg_h = min(target_h, max(2, int(round(ch * fg_scale))))
    fg = cv2.resize(card, (fg_w, fg_h), interpolation=cv2.INTER_LINEAR)
    px = max(0, (target_w - fg_w) // 2)
    py = max(0, min(target_h - fg_h, int(round((target_h - fg_h) * 0.45))))
    backdrop[py : py + fg_h, px : px + fg_w] = fg
    return backdrop


class WidePortrait(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    start: float = Field(ge=0)
    end: float = Field(gt=0)
    upper_center: float = Field(ge=0, le=1)
    lower_center: float = Field(ge=0, le=1)
    crop_width: float = Field(default=.53, ge=.4, le=.7)

    @model_validator(mode="after")
    def nonempty(self):
        if self.end <= self.start:
            raise ValueError("A two-person reframe requires an increasing source range.")
        return self

    def includes(self, source_time):
        return self.start <= source_time < self.end

    def compose(self, frame, width, height):
        """Preserve the source's top edge, including any attribution in the recorded crop."""
        source_h,source_w=frame.shape[:2]
        panel_h=round(height*.292)
        seam=max(2,round(height*.003))
        crop_w=max(1,round(source_w*self.crop_width))
        crop_h=max(1,min(source_h,round(crop_w*panel_h/width)))
        canvas=np.full((height,width,3),(23,21,19),np.uint8)
        for center,y in ((self.upper_center,0),(self.lower_center,panel_h+seam)):
            left=max(0,min(source_w-crop_w,round(source_w*center-crop_w/2)))
            crop=frame[:crop_h,left:left+crop_w]
            canvas[y:y+panel_h]=cv2.resize(crop,(width,panel_h),interpolation=cv2.INTER_LINEAR)
        return canvas
