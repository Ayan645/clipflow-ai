"""Local OCR/OpenCV visual-highlight detection adapted from MIT-licensed FerventOrange/cutpoint.

Modules adapted:
- `score_readout.py`: confirmed runs, hold/gap gates, misread bounce coalescing, clock/ammo
  auto-disabling, and plausible vs odd jump detection.
- `menu_rules.py` / `killfeed.py`: menu-frame suppression and deduplicated kill/banner OCR reads.
- `scoring.py`: idempotent `score_pre_events` event-boost scoring with reaction lookahead.

Uses only already-installed local FFmpeg/OpenCV and `tesseract` CLI. Zero paid APIs or downloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
import csv
import io
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

SCORE_CONFIRM = 2
SCORE_MIN_CONF = 0.65
SCORE_HOLD_S = 10.0
SCORE_MAX_GAP_S = 60.0
SCORE_MAX_VALUES = 12
SCORE_JUMP_READS = 3
SCORE_MAX_ODD_JUMPS = 3
LOOKAHEAD_S = 10.0
MAX_BOOST = 30.0

KILLFEED_PATTERNS = re.compile(
    r"\b(?:killed|eliminated|headshot|ace|clutch|defused|planted|victory|goal|penalty|"
    r"free[- ]?kick|scored|knocked|wiped|double kill|triple kill|quadra|penta|win|won round|mvp)\b",
    re.I,
)
MENU_KEYWORDS = re.compile(
    r"\b(?:resume|settings|options|quit|exit|main menu|lobby|matchmaking|loading|"
    r"play again|graphics|audio|controls|paused|leaderboard|shop|store|inventory)\b",
    re.I,
)
_DIGIT_RE = re.compile(r"^\d{1,3}$")

SCORE_ROI_PRESETS: dict[str, tuple[float, float, float, float]] = {
    "top_center": (0.28, 0.0, 0.72, 0.14),
    "top_left": (0.01, 0.01, 0.34, 0.14),
    "bottom_left": (0.01, 0.82, 0.38, 0.98),
}

EVENT_POINTS = {
    "player_kill": 6.0,
    "multikill": 10.0,
    "banner": 7.0,
    "score": 8.0,
}


@dataclass(frozen=True)
class ScoreRules:
    max_step: int = 1
    digits: int = 2
    max_values: int | None = SCORE_MAX_VALUES
    increase_only: bool = False
    hold_sec: float = SCORE_HOLD_S
    confirm_reads: int = SCORE_CONFIRM
    max_gap_sec: float = SCORE_MAX_GAP_S
    jump_reads: int = SCORE_JUMP_READS
    max_odd_jumps: int = SCORE_MAX_ODD_JUMPS


GAMEPLAY_SCORE_RULES = ScoreRules()
OVERLAY_SCORE_RULES = ScoreRules(max_step=6, digits=3, max_values=None, increase_only=True, hold_sec=6.0)


def parse_score_value(text: str, digits: int = 2) -> int | None:
    clean = re.sub(r"[^0-9]", "", text.strip())
    if not clean or len(clean) > digits or not _DIGIT_RE.match(clean):
        return None
    if ":" in text or "." in text:
        return None  # Reject clock / decimal HUD readouts outright.
    return int(clean)


@dataclass
class _ScoreRun:
    value: int
    first: float
    last: float
    n: int
    conf: float

    def held(self) -> float:
        return self.last - self.first


def _join(a: _ScoreRun, b: _ScoreRun) -> _ScoreRun:
    return _ScoreRun(a.value, a.first, b.last, a.n + b.n, a.conf + b.conf)


def _score_runs(reads: list[tuple[float, int, float]], rules: ScoreRules) -> list[_ScoreRun]:
    runs: list[_ScoreRun] = []
    for t, v, c in sorted(reads, key=lambda r: r[0]):
        last = runs[-1] if runs else None
        if last is not None and last.value == v and t - last.last <= rules.max_gap_sec:
            last.last, last.n, last.conf = t, last.n + 1, last.conf + c
        else:
            runs.append(_ScoreRun(v, t, t, 1, c))
    out: list[_ScoreRun] = []
    for r in (r for r in runs if r.n >= rules.confirm_reads):
        if out and out[-1].value == r.value and r.first - out[-1].last <= rules.max_gap_sec:
            out[-1] = _join(out[-1], r)
        else:
            out.append(r)
    # Coalesce transient misread bounce-backs (A -> B -> A within hold_sec).
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1 : i + 2]
        if a.value == c.value and b.held() < rules.hold_sec and c.first - a.last <= rules.max_gap_sec:
            out[i - 1 : i + 2] = [_join(a, c)]
            i = max(1, i - 1)
        else:
            i += 1
    return out


class ScoreTracker:
    """Slot-based HUD scoreboard tracker rejecting clocks, ammo counters, and repeated values."""

    def __init__(self, rules: ScoreRules | None = None, slot_px: float = 40.0) -> None:
        self.rules = rules or GAMEPLAY_SCORE_RULES
        self._half = slot_px / 2.0
        self.reads: dict[tuple[str, int], list[tuple[float, int, float]]] = {}
        self._slots: dict[str, list[float]] = {}

    def _slot(self, region: str, cx: float) -> int:
        xs = self._slots.setdefault(region, [])
        for x in xs:
            if abs(cx - x) <= self._half:
                return round(x)
        xs.append(cx)
        return round(cx)

    def see(self, t: float, region: str, items: list[tuple[float, str, float]]) -> None:
        """Record `(center_x_px, raw_text, confidence_0_to_1)` observations at time `t`."""
        best: dict[int, tuple[int, float]] = {}
        for cx, text, conf in items:
            if conf < SCORE_MIN_CONF:
                continue
            val = parse_score_value(text, self.rules.digits)
            if val is None:
                continue
            slot = self._slot(region, cx)
            if slot not in best or conf > best[slot][1]:
                best[slot] = (val, float(conf))
        for slot, (val, conf) in best.items():
            self.reads.setdefault((region, slot), []).append((t, val, conf))

    def _in_play(self, a: _ScoreRun, b: _ScoreRun) -> bool:
        return a.held() >= self.rules.hold_sec and (b.first - a.last) <= self.rules.max_gap_sec

    def _direction(self, runs: list[_ScoreRun]) -> int:
        if self.rules.increase_only:
            return 1
        return next(
            (
                1 if b.value > a.value else -1
                for a, b in pairwise(runs)
                if 1 <= abs(b.value - a.value) <= self.rules.max_step and self._in_play(a, b)
            ),
            0,
        )

    def _jumps(self, runs: list[_ScoreRun]) -> tuple[set[int], int]:
        step = self._direction(runs)
        if step == 0:
            return set(), 0
        plausible: set[int] = set()
        odd = 0
        for i, (a, b) in enumerate(pairwise(runs), 1):
            if (b.value - a.value) * step <= self.rules.max_step or (b.first - a.last) > self.rules.max_gap_sec:
                continue
            fell_back = (
                i + 1 < len(runs)
                and abs(runs[i + 1].value - a.value) <= self.rules.max_step
                and (runs[i + 1].first - b.first) <= self.rules.max_gap_sec
            )
            if step > 0 and b.held() >= self.rules.hold_sec and b.n >= self.rules.jump_reads and not fell_back:
                plausible.add(i)
            elif b.held() >= self.rules.hold_sec:
                odd += 1
        return plausible, odd

    def finish(self, menu_times: set[float] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        masked = menu_times or set()
        events: list[dict[str, Any]] = []
        stats: dict[str, Any] = {}
        rules = self.rules
        for (region, slot), reads in self.reads.items():
            filtered = [r for r in reads if round(r[0], 2) not in masked and r[0] not in masked]
            runs = _score_runs(filtered, rules)
            spans = [b.first - a.first for a, b in pairwise(runs)]
            unique_vals = len({r.value for r in runs})
            _, odd_jumps = self._jumps(runs)
            disabled = (
                (rules.max_values is not None and unique_vals > rules.max_values)
                or (len(spans) >= 2 and float(np.median(spans)) < rules.hold_sec)
                or odd_jumps >= rules.max_odd_jumps
            )
            found: list[dict[str, Any]] = []
            if not disabled:
                step = 1 if rules.increase_only else 0
                plausible, _ = self._jumps(runs)
                for i, (a, b) in enumerate(pairwise(runs), 1):
                    d = b.value - a.value
                    if not self._in_play(a, b) or not (1 <= abs(d) <= rules.max_step or i in plausible):
                        continue
                    if step and (d > 0) != (step > 0):
                        continue
                    step = 1 if d > 0 else -1
                    found.append(
                        {
                            "t": round(b.first, 2),
                            "prev_t": round(a.last, 2),
                            "type": "score",
                            "kind": "ocr",
                            "region": region,
                            "slot": slot,
                            "from_value": a.value,
                            "to_value": b.value,
                            "confidence": round(min(1.0, (a.conf / max(1, a.n) + b.conf / max(1, b.n)) * 0.5), 3),
                        }
                    )
            events.extend(found)
            stats[f"{region}@{slot}"] = {
                "reads": len(reads),
                "values": unique_vals,
                "changes": len(found),
                "disabled": disabled,
            }
        return sorted(events, key=lambda e: e["t"]), stats


class KillFeedDetector:
    """Deduplicated OCR event detector for kill-feed rows and win/goal banners."""

    def __init__(self, cooldown_sec: float = 3.0, min_conf: float = 0.60) -> None:
        self.cooldown_sec = cooldown_sec
        self.min_conf = min_conf
        self._last_seen: dict[str, float] = {}
        self.events: list[dict[str, Any]] = []

    def see(self, t: float, lines: list[tuple[str, float]], *, is_menu: bool = False) -> None:
        if is_menu:
            return
        for raw_text, conf in lines:
            if conf < self.min_conf:
                continue
            text = " ".join(raw_text.strip().split())
            if len(text) < 3 or MENU_KEYWORDS.search(text):
                continue
            match = KILLFEED_PATTERNS.search(text)
            if not match:
                continue
            norm = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
            prev_t = self._last_seen.get(norm)
            if prev_t is not None and (t - prev_t) < self.cooldown_sec:
                continue
            self._last_seen[norm] = t
            kw = match.group(0).lower()
            ev_type = (
                "multikill"
                if any(k in kw for k in ("double", "triple", "quadra", "penta", "ace"))
                else ("banner" if any(k in kw for k in ("victory", "goal", "won round", "mvp", "clutch")) else "player_kill")
            )
            self.events.append(
                {
                    "t": round(t, 2),
                    "type": ev_type,
                    "kind": "ocr",
                    "text": text[:96],
                    "matched_term": kw,
                    "confidence": round(float(conf), 3),
                }
            )


def is_menu_frame(frame_bgr: np.ndarray, ocr_text: str = "") -> bool:
    """Detect menu/pause/loading screens via keyword hits + flat-panel low-action geometry."""
    hits = len(MENU_KEYWORDS.findall(ocr_text or ""))
    if hits >= 2:
        return True
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    std = float(np.std(gray))
    if std < 8.0:
        return True  # Loading / solid transition card.
    if hits >= 1:
        edges = cv2.Canny(gray, 80, 160)
        edge_density = float(np.mean(edges > 0))
        if edge_density < 0.08:
            return True
    return False


def _run_tesseract_tsv(img: np.ndarray, ocr_bin: str, scale: float, psm: str = "6") -> list[tuple[float, str, float]]:
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        return []
    try:
        run = subprocess.run(
            [ocr_bin, "stdin", "stdout", "--psm", psm, "tsv"],
            input=buf.tobytes(),
            capture_output=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if run.returncode != 0:
        return []
    items: list[tuple[float, str, float]] = []
    reader = csv.DictReader(io.StringIO(run.stdout.decode(errors="replace")), delimiter="\t")
    for row in reader:
        txt = (row.get("text") or "").strip()
        if not txt:
            continue
        try:
            conf = float(row.get("conf", -1.0)) / 100.0
            left = float(row.get("left", 0.0)) / scale
            width = float(row.get("width", 0.0)) / scale
        except (TypeError, ValueError):
            continue
        if conf <= 0.0:
            continue
        items.append((left + width * 0.5, txt, conf))
    return items


def _bright_colored_text_mask(crop_bgr: np.ndarray) -> np.ndarray | None:
    """Isolate saturated yellow/gold/bright HUD banners as black text on white canvas for Tesseract."""
    hsv = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2HSV)
    # Yellow/amber/gold banners (e.g. "TRIPLE KILL", "MVP", trophy tags)
    yellow = cv2.inRange(hsv, np.array([14, 90, 140], dtype=np.uint8), np.array([42, 255, 255], dtype=np.uint8))
    frac = float(np.mean(yellow > 0))
    if frac < 0.002 or frac > 0.35:
        return None
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    cleaned = cv2.morphologyEx(yellow, cv2.MORPH_CLOSE, kernel)
    # Black text on pure white padded border yields highest Tesseract recall.
    inv = 255 - cleaned
    return cv2.copyMakeBorder(inv, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=255)


def ocr_roi_tsv(
    frame_bgr: np.ndarray,
    ocr_bin: str,
    *,
    enable_contrast_fallback: bool = True,
) -> list[tuple[float, str, float]]:
    """Run local Tesseract TSV OCR on an ROI crop returning `(center_x_px, text, conf_0_1)`."""
    # Upscale small HUD text cleanly for reliable digit and banner recognition.
    h, _ = frame_bgr.shape[:2]
    scale = 2.0 if h < 140 else 1.0
    crop = cv2.resize(frame_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale > 1.0 else frame_bgr
    primary = _run_tesseract_tsv(crop, ocr_bin, scale, psm="6")
    if not enable_contrast_fallback:
        return primary

    # Keep primary if it already matched a kill/banner keyword or confident digits.
    joined = " ".join(t for _, t, _ in primary)
    if KILLFEED_PATTERNS.search(joined) or any(c >= SCORE_MIN_CONF and parse_score_value(t, 3) is not None for _, t, c in primary):
        return primary

    # Fallback 1: bright yellow/gold HUD banner mask (handles stylized game banners).
    mask = _bright_colored_text_mask(crop)
    if mask is not None:
        masked_items = _run_tesseract_tsv(mask, ocr_bin, scale, psm="11")
        masked_joined = " ".join(t for _, t, _ in masked_items)
        if KILLFEED_PATTERNS.search(masked_joined) or any(c >= 0.55 for _, _, c in masked_items):
            # Shift x-coordinates back for the 12px border added during masking.
            shifted = [(max(0.0, x - 12.0 / scale), t, c) for x, t, c in masked_items]
            if KILLFEED_PATTERNS.search(masked_joined) or not primary:
                return shifted

    # Fallback 2: inverted Otsu grayscale for white text over busy dark backgrounds.
    if not primary:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        otsu_items = _run_tesseract_tsv(thresh, ocr_bin, scale, psm="6")
        if otsu_items:
            return otsu_items
    return primary


def group_lines_from_items(items: list[tuple[float, str, float]]) -> list[tuple[str, float]]:
    """Join word tokens inside one OCR strip into a single line with mean confidence."""
    if not items:
        return []
    text = " ".join(t for _, t, _ in items)
    conf = sum(c for _, _, c in items) / len(items)
    return [(text, conf)]


def analyze_visual_highlights(
    video_path: Path,
    *,
    sample_fps: float = 1.0,
    max_duration_sec: float = 120.0,
    score_roi_norm: tuple[float, float, float, float] | None = None,
    score_roi_preset: str = "top_center",
    feed_roi_norm: tuple[float, float, float, float] = (0.55, 0.06, 0.99, 0.36),
    score_rules: ScoreRules = OVERLAY_SCORE_RULES,
) -> dict[str, Any]:
    """Scan local gameplay/sports footage for scoreboard changes, kill-feed/banners, and menu spans."""
    if score_roi_norm is None:
        if score_roi_preset not in SCORE_ROI_PRESETS:
            raise ValueError(f"Unknown score_roi_preset '{score_roi_preset}'. Choose one of {sorted(SCORE_ROI_PRESETS)}.")
        score_roi_norm = SCORE_ROI_PRESETS[score_roi_preset]
    ocr_bin = shutil.which("tesseract")
    if not ocr_bin:
        return {"status": "unavailable", "reason": "tesseract not installed", "events": [], "menu_times": []}

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"status": "unavailable", "reason": f"cannot open {video_path.name}", "events": [], "menu_times": []}

    score_tracker = ScoreTracker(rules=score_rules, slot_px=42.0)
    feed_detector = KillFeedDetector(cooldown_sec=3.0, min_conf=0.55)
    menu_times: set[float] = set()
    sampled = 0
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        dur = min(max_duration_sec, total_frames / max(1.0, fps)) if total_frames > 0 else max_duration_sec
        step_sec = 1.0 / max(0.25, sample_fps)
        t = 0.0
        while t < dur:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            sampled += 1
            h, w = frame.shape[:2]
            sx1, sy1, sx2, sy2 = (
                int(score_roi_norm[0] * w), int(score_roi_norm[1] * h),
                int(score_roi_norm[2] * w), int(score_roi_norm[3] * h),
            )
            fx1, fy1, fx2, fy2 = (
                int(feed_roi_norm[0] * w), int(feed_roi_norm[1] * h),
                int(feed_roi_norm[2] * w), int(feed_roi_norm[3] * h),
            )
            score_crop = frame[sy1:sy2, sx1:sx2]
            feed_crop = frame[fy1:fy2, fx1:fx2]

            score_items = ocr_roi_tsv(score_crop, ocr_bin) if score_crop.size else []
            feed_items = ocr_roi_tsv(feed_crop, ocr_bin) if feed_crop.size else []
            combined_text = " ".join([*(x[1] for x in score_items), *(x[1] for x in feed_items)])
            menu = is_menu_frame(frame, combined_text)
            rt = round(t, 2)
            if menu:
                menu_times.add(rt)
            else:
                score_tracker.see(rt, "scoreboard", score_items)
                feed_detector.see(rt, group_lines_from_items(feed_items), is_menu=False)
            t += step_sec
    finally:
        cap.release()

    score_events, slot_stats = score_tracker.finish(menu_times)
    all_events = sorted([*score_events, *feed_detector.events], key=lambda e: e["t"])
    return {
        "status": "ok",
        "sampled_frames": sampled,
        "menu_times": sorted(menu_times),
        "slot_stats": slot_stats,
        "events": all_events,
    }


def rescore_candidates_with_events(
    candidates: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    lookahead_sec: float = LOOKAHEAD_S,
    max_boost: float = MAX_BOOST,
    score_key: str = "retention_score",
) -> list[dict[str, Any]]:
    """Idempotently boost highlight candidates using visual events inside `[start, end + lookahead]`."""
    rescored: list[dict[str, Any]] = []
    for cand in candidates:
        item = dict(cand)
        base = float(item.get("score_pre_events", item.get(score_key, 0.0)))
        item["score_pre_events"] = round(base, 2)
        c_start = float(item.get("start_sec", 0.0))
        c_end = float(item.get("end_sec", c_start)) + max(0.0, lookahead_sec)
        matched = [ev for ev in events if c_start <= float(ev.get("t", -1.0)) <= c_end]
        boost = 0.0
        for ev in matched:
            pts = EVENT_POINTS.get(str(ev.get("type", "")), 4.0)
            conf = float(ev.get("confidence", 1.0))
            boost += pts * max(0.4, min(1.0, conf))
        boost = min(max_boost, boost)
        item["event_boost"] = round(boost, 2)
        item["visual_event_count"] = len(matched)
        item[score_key] = round(min(100.0, base + boost), 2)
        rescored.append(item)
    return sorted(rescored, key=lambda c: float(c.get(score_key, 0.0)), reverse=True)
