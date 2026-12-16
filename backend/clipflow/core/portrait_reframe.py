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
