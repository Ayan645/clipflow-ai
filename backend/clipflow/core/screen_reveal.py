"""Opt-in visual focus mark on an emerging, pixel-confirmed panel.

The detector sees only the clean, framed output plate. Its evidence is an observed
geometry (including writable padding), not OCR, a transcript, a screen-recording
classification, a confidence claim about its content, or a manual coordinate.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite
from typing import Iterable

import cv2
import numpy as np

from clipflow.core.graphics_timeline import EditorialEvent, MotionKeyframe, MotionTrack

_EVENT_DECISION = "tracked_screen_reveal"
# Descriptive durations on the output clock, not media- or word-specific anchors.
_WRITE_SEC, _HOLD_SEC, _EXIT_SEC = .32, .86, .23
_LIFETIME = _WRITE_SEC + _HOLD_SEC + _EXIT_SEC


@dataclass(frozen=True)
class PixelBox:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def overlaps(self, other: PixelBox) -> bool:
        return (min(self.right, other.right) > max(self.left, other.left)
                and min(self.bottom, other.bottom) > max(self.top, other.top))

    def normalized(self, width: int, height: int) -> dict[str, float]:
        return {"x": self.left / width, "y": self.top / height,
                "width": self.width / width, "height": self.height / height}


@dataclass(frozen=True)
class _PanelObservation:
    panel: PixelBox
    rail: PixelBox
    luma: int


@dataclass(frozen=True)
class RevealPaint:
    """Only the detected padding may be painted; no pixels outside the rail."""
    rail: PixelBox
    age: float
    luma: int


def reveal_has_editorial_conflict(
    events: Iterable[EditorialEvent], t_out: float, *, depth_title_in_paint: bool, frame_center: float | None = None,
) -> bool:
    # A planned depth title is advice: its renderer can decline it. Guard
    # actual behind-subject paint separately instead of blocking on the note.
    center = t_out if frame_center is None else frame_center
    # Coexist with both start-clock native and center-clock overlay consumers.
    return depth_title_in_paint or any(
        e.kind in {"transition", "diagram", "title", "ledger"} and e.start <= center and t_out < e.end
        for e in events
    )


def _iou(a: PixelBox, b: PixelBox) -> float:
    intersection = (max(0, min(a.right, b.right) - max(a.left, b.left))
                    * max(0, min(a.bottom, b.bottom) - max(a.top, b.top)))
    return intersection / (a.width*a.height + b.width*b.height - intersection)


def _flat_luma(patch: np.ndarray, maximum_delta: float) -> int | None:
    if patch.size == 0:
        return None
    # Padding is writable only if it's actually empty. Running on the small
    # proxy is not enough: we confirm the chosen rail again at output resolution.
    lo, hi, _, _ = cv2.minMaxLoc(patch)
    return int(round((lo + hi) / 2)) if hi - lo <= maximum_delta else None


def _panel_observations(
    gray: np.ndarray,
    plate: np.ndarray,
    safe: PixelBox,
    protected: tuple[PixelBox, ...],
) -> tuple[list[_PanelObservation], bool]:
    """Returns safe observations and whether any panel-like structure was seen.

    Unsafe and multiple distinct candidates block arming; they are not evidence
    that a quiet plate was empty. Keep proxy work and contour count bounded.
    """
    dh, dw = gray.shape
    h, w = plate.shape[:2]
    lo, hi, _, _ = cv2.minMaxLoc(gray)
    if hi - lo < 35:
        return [], False
    edges = cv2.Canny(gray, 50, 140)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) > 80:
        return [], True  # reject clutter rather than guess among too many shapes

    observations: list[_PanelObservation] = []
    recognized: list[PixelBox] = []
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:20]:
        x, y, bw, bh = cv2.boundingRect(contour)
        if not (.32*dw <= bw <= .84*dw and .15*dh <= bh <= .41*dh and .78 <= bw/bh <= 2.55):
            continue
        if not (2 <= x < x+bw < dw-2 and 2 <= y < y+bh < dh-2):
            continue  # a clipped panel is not tracked evidence
        approx = cv2.approxPolyDP(contour, .025*cv2.arcLength(contour, True), True)
        if len(approx) != 4 or not cv2.isContourConvex(approx) or cv2.contourArea(approx) < .85*bw*bh:
            continue
        corners = {(int(px >= x + bw*.5), int(py >= y + bh*.5)) for px, py in approx[:, 0, :]
                   if min(px-x, x+bw-1-px) <= .10*bw and min(py-y, y+bh-1-py) <= .10*bh}
        if len(corners) != 4:
            continue  # only nearly axis-aligned regions with all corners observed
        sx, sy = w/dw, h/dh
        bounds = PixelBox(round(x*sx), round(y*sy), round((x+bw)*sx), round((y+bh)*sy))
        if any(_iou(bounds, other) >= .86 for other in recognized):
            continue  # RETR_LIST may find both sides of the same closed edge

        px, py = max(3, round(bw*.10)), max(3, round(bh*.12))
        body = gray[y+py:y+bh-py, x+px:x+bw-px]
        if body.size == 0:
            continue
        base = float(np.median(body))
        glyphs = (np.abs(body.astype(np.float32)-base) > 34).astype(np.uint8)
        density = float(glyphs.mean())
        if not .023 <= density <= .27:
            continue
        _, _, stats, _ = cv2.connectedComponentsWithStats(glyphs, connectivity=8)
        # Require several short distinct rows/blocks, not a solid picture,
        # rectangular crop plane, frame border, or moving face alone.
        strokes = [(int(c[1]), int(c[3])) for c in stats[1:]
                   if c[4] >= 6 and .08*bw <= c[2] <= .68*bw and
                   1 <= c[3] <= .12*bh and c[2] >= 2*c[3]]
        row_centers = sorted(yy + hh*.5 for yy, hh in strokes)
        if len(strokes) < 3 or row_centers[-1]-row_centers[0] < .16*bh:
            continue
        recognized.append(bounds)

        gap_x, gap_y = max(5, round(bounds.width*.08)), max(4, round(bounds.height*.06))
        rail_height = max(16, round(bounds.height*.10))
        for ry in (bounds.top+gap_y, bounds.bottom-gap_y-rail_height):
            rail = PixelBox(bounds.left+gap_x, ry, bounds.right-gap_x, ry+rail_height)
            if (rail.left < safe.left or rail.right > safe.right or rail.top < safe.top
                    or rail.bottom > safe.bottom or any(rail.overlaps(zone) for zone in protected)
                    or rail.width < 36):
                continue
            rail_rgb = plate[rail.top:rail.bottom, rail.left:rail.right]
            rail_luma = _flat_luma(cv2.cvtColor(rail_rgb, cv2.COLOR_BGR2GRAY), 15)
            if rail_luma is not None and abs(base-rail_luma) <= 20:
                observations.append(_PanelObservation(bounds, rail, rail_luma))
                break
    return observations if len(recognized) == 1 else [], bool(recognized)


class ScreenReveal:
    """CFR frame-driven observer; at most two short graphics per opted-in render."""

    def __init__(self, width: int, height: int, fps: float, safe: PixelBox):
        if not 0 < fps <= 120 or not isfinite(fps):
            raise ValueError("Invalid output FPS for screen reveal")
        self.width, self.height, self.fps, self.safe = width, height, fps, safe
        self._proxy_width = min(width, 220)
        self._proxy_height = min(height, max(1, round(height*self._proxy_width/max(1,width))), 410)
        self._blank_min = max(3, ceil(fps*.22))
        self._confirm_min = max(3, ceil(fps*.12))
        self._blank_run = self._support = 0
        self._armed = False
        self._previous_frame: int | None = None
        self._last_gray: np.ndarray | None = None
        self._last_observation: _PanelObservation | None = None
        self._first_painted: _PanelObservation | None = None
        self._active_start: int | None = None
        self._cooldown_until = 0
        self.events: list[EditorialEvent] = []

    def _clear_candidate(self) -> None:
        self._blank_run = self._support = 0
        self._armed = False
        self._last_observation = None

    def finish(self, end_sec: float) -> None:
        """Close an active event on the exclusive cut/loss/output boundary."""
        self._close(max(0., end_sec))

    def _close(self, end: float) -> None:
        if self._active_start is None or self._first_painted is None:
            return
        start = self._active_start/self.fps
        posed = self._first_painted
        self._active_start = None
        self._first_painted = None
        self._cooldown_until = ceil((end+1.5)*self.fps)
        if end <= start:
            return
        span = end-start
        spread = min(_WRITE_SEC, span)
        opacity = [MotionKeyframe(time=0, value=1)]
        if span > _WRITE_SEC + _HOLD_SEC:
            opacity.extend([
                MotionKeyframe(time=_WRITE_SEC+_HOLD_SEC, value=1),
                MotionKeyframe(time=span, value=max(0., 1-(span-_WRITE_SEC-_HOLD_SEC)/_EXIT_SEC)),
            ])
        self.events.append(EditorialEvent(
            kind="diagram", decision=_EVENT_DECISION, start=start, end=end,
            reason="Newly detected panel geometry persisted and its blank padding could hold a focus mark.",
            motion=[
                MotionTrack(property="reveal", keys=[
                    MotionKeyframe(time=0, value=0),
                    MotionKeyframe(time=spread, value=1-(1-spread/_WRITE_SEC)**3, easing="out_cubic"),
                ]),
                MotionTrack(property="opacity", keys=opacity),
            ],
            payload={"evidence":"observed_panel_pixels", "clock":"output_cfr",
                     "first_region":posed.panel.normalized(self.width,self.height),
                     "first_paint_rail":posed.rail.normalized(self.width,self.height)},
        ))

    def observe(
        self,
        plate: np.ndarray,
        frame_index: int,
        *,
        cut: bool = False,
        blocked: bool = False,
        protected: Iterable[PixelBox] = (),
    ) -> RevealPaint | None:
        t = frame_index/self.fps
        discontinuous = self._previous_frame is not None and frame_index != self._previous_frame+1
        self._previous_frame = frame_index
        if len(self.events) >= 2 or self.width < 96 or self.height < 160:
            return None
        if cut or blocked or discontinuous or plate.shape != (self.height, self.width, 3):
            self._close(t)
            self._clear_candidate()
            self._last_gray = None
            return None

        sample = cv2.resize(plate, (self._proxy_width, self._proxy_height), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        prev, self._last_gray = self._last_gray, g
        if prev is not None and float(np.mean(cv2.absdiff(prev, g) > 44)) > .47:
            # A hard picture cut absent from the scene cache still cancels the
            # old track. A small panel entering is local, not a global cut.
            self._close(t)
            self._clear_candidate()
            return None
        observations, recognized = _panel_observations(g, plate, self.safe, tuple(protected))
        obs = observations[0] if len(observations) == 1 else None
        stable = (obs is not None and self._last_observation is not None
                  and _iou(obs.panel, self._last_observation.panel) >= .78)
        self._last_observation = obs

        if self._active_start is not None:
            age = (frame_index-self._active_start)/self.fps
            if obs is None or not stable or age >= _LIFETIME:
                self._close(t)
                self._clear_candidate()
                return None  # don't extrapolate even a single frame
            return RevealPaint(obs.rail, age, obs.luma)

        if obs is None:
            if recognized:
                self._clear_candidate()
            else:
                self._blank_run += 1
                self._armed = self._blank_run >= self._blank_min
                self._support = 0
            return None
        self._blank_run = 0
        self._support = (self._support + 1) if stable else 1
        if (
            not self._armed or self._support < self._confirm_min
            or frame_index < self._cooldown_until or len(self.events) >= 2
        ):
            return None
        self._armed = False
        self._active_start = frame_index
        self._first_painted = obs
        return RevealPaint(obs.rail, 0., obs.luma)


def paint_reveal(canvas: np.ndarray, mark: RevealPaint) -> None:
    """Draw an ease-out travelling leader and aperture only inside confirmed padding."""
    b = mark.rail
    base = canvas[b.top:b.bottom, b.left:b.right]
    if base.size == 0:
        return
    paint = base.copy()
    w, h = b.width, b.height
    progress = 1.0-max(0.0, 1.0-mark.age/_WRITE_SEC)**3
    fade = max(0.0, min(1.0, (_LIFETIME-mark.age)/_EXIT_SEC))
    if fade <= 0:
        return
    ink = (53, 48, 146) if mark.luma > 130 else (111, 205, 244)
    faint = (104, 104, 143) if mark.luma > 130 else (118, 150, 175)
    thickness = max(1, round(h*.10))
    x0, x1 = round(w*.11), round(w*.89)
    pos = round(x0 + (x1-x0)*progress)
    y = h//2
    r = max(3, round(h*.26))
    cv2.line(paint, (x0,y), (pos,y), ink, thickness, cv2.LINE_AA)
    cv2.line(paint, (x0,y-r), (x0,y+r), faint, thickness, cv2.LINE_AA)
    # Aperture opens as the leader arrives; no labels or copied source text.
    cv2.circle(paint, (pos,y), r, ink, thickness, cv2.LINE_AA)
    if progress > .62:
        cv2.line(paint, (pos,y-r-2), (pos,max(1,y-r-5)), faint, 1, cv2.LINE_AA)
        cv2.line(paint, (pos,y+r+2), (pos,min(h-2,y+r+5)), faint, 1, cv2.LINE_AA)
    cv2.addWeighted(paint, fade, base, 1.-fade, 0., dst=base)
