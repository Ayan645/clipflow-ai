"""Content-aware cinematic transitions, match-cut scoring, and automatic rejection.

Adapted from MIT-licensed `dhia-eddine-mahdaoui/eisencut` (`suit.py`, `director.py`,
`polish.py`, and `tools/transition_lab.py`). Uses only existing ClipFlow OpenCV/NumPy/FFmpeg
dependencies with zero external model downloads.
"""

from __future__ import annotations

from itertools import groupby
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np

BARE_RIM_LIMIT = 0.06


def _frontal_haar():
    xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not xml.exists():
        xml = Path(cv2.__file__).parent / "data" / "haarcascade_frontalface_default.xml"
    if not xml.exists():
        return None
    det = cv2.CascadeClassifier(str(xml))
    return None if det.empty() else det


def detect_heads(frame_bgr: np.ndarray) -> list[dict[str, Any]]:
    """Return normalized face boxes sorted largest-first (`[x0, y0, x1, y1]`, `h`, `cx`, `cy`)."""
    det = _frontal_haar()
    if det is None:
        return []
    h, w = frame_bgr.shape[:2]
    scale = min(1.0, 640.0 / max(1, w))
    small = (
        cv2.resize(frame_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        if scale < 1.0
        else frame_bgr
    )
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sh, sw = gray.shape[:2]
    faces = det.detectMultiScale(gray, 1.12, 4, minSize=(24, 24))
    out: list[dict[str, Any]] = []
    for (fx, fy, fw, fh) in faces:
        out.append(
            {
                "box": [round(fx / sw, 4), round(fy / sh, 4), round((fx + fw) / sw, 4), round((fy + fh) / sh, 4)],
                "cx": round((fx + fw * 0.5) / sw, 4),
                "cy": round((fy + fh * 0.5) / sh, 4),
                "h": round(fh / sh, 4),
            }
        )
    return sorted(out, key=lambda item: -item["h"])


def detect_dark_disc(frame_bgr: np.ndarray) -> dict[str, Any] | None:
    """Detect a round dark target (lens, wheel, tunnel, iris) with bright surrounding ring."""
    h, w = frame_bgr.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY), (0, 0), 1.6)
    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT_ALT,
        1.5,
        max(12.0, h / 6.0),
        param1=240,
        param2=0.88,
        minRadius=max(6, int(h * 0.025)),
        maxRadius=max(12, int(h * 0.24)),
    )
    if circles is None:
        return None
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    angles = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    cos_a, sin_a = np.cos(angles), np.sin(angles)
    best: dict[str, Any] | None = None
    for x, y, r in circles[0][:10, :3]:
        u = np.clip((x + r * cos_a).astype(int), 0, w - 1)
        v = np.clip((y + r * sin_a).astype(int), 0, h - 1)
        out_grad = gx[v, u] * cos_a + gy[v, u] * sin_a
        full = float((out_grad > 35).mean())
        if full < 0.72 or not (0.12 < x / w < 0.88 and 0.12 < y / h < 0.88):
            continue
        cand = {
            "at": [round(float(x / w), 4), round(float(y / h), 4)],
            "r": round(float(r / h), 5),
            "good": round(0.8 * full, 3),
        }
        if best is None or cand["good"] > best["good"]:
            best = cand
    return best


def uncovered_rim(own: tuple[float, float, float], other: tuple[float, float, float], aspect: float) -> float:
    """Estimate maximum edge overhang when morphing `own` pose toward midpoint with `other`."""
    mid_x = (own[0] + other[0]) * 0.5
    mid_y = (own[1] + other[1]) * 0.5
    mid_h = math.sqrt(max(1e-6, own[2] * other[2]))
    scale = own[2] / mid_h
    worst = 0.0
    for u in (0.0, 1.0):
        for v in (0.0, 1.0):
            dx = (u - mid_x) * aspect * scale
            dy = (v - mid_y) * scale
            px = own[0] + dx / max(1e-6, aspect)
            py = own[1] + dy
            worst = max(worst, -px * aspect, (px - 1.0) * aspect, -py, py - 1.0)
    return round(worst, 4)


def motion_vector_summary(prev_bgr: np.ndarray, curr_bgr: np.ndarray) -> dict[str, float]:
    """Compute dominant horizontal/vertical optical flow direction and magnitude."""
    ga = cv2.cvtColor(cv2.resize(prev_bgr, (240, 135)), cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(cv2.resize(curr_bgr, (240, 135)), cv2.COLOR_BGR2GRAY)
    flow = cv2.calcOpticalFlowFarneback(ga, gb, None, 0.5, 2, 13, 2, 5, 1.1, 0)
    mx = float(np.median(flow[..., 0]))
    my = float(np.median(flow[..., 1]))
    mag = float(math.hypot(mx, my))
    return {"vx": round(mx, 3), "vy": round(my, 3), "mag": round(mag, 3)}


def measure_pair_match(frame_a: np.ndarray, frame_b: np.ndarray, aspect: float | None = None) -> dict[str, Any] | None:
    """Score match-cut geometry between outgoing and incoming shot frames."""
    h, w = frame_a.shape[:2]
    asp = aspect if aspect is not None else (w / max(1, h))
    ha = detect_heads(frame_a)
    hb = detect_heads(frame_b)

    def _alone(heads: list[dict[str, Any]]) -> bool:
        return bool(heads) and heads[0]["h"] >= 0.14 and (len(heads) < 2 or heads[1]["h"] < 0.55 * heads[0]["h"])

    if _alone(ha) and _alone(hb):
        a_pose = (ha[0]["cx"], ha[0]["cy"], ha[0]["h"])
        b_pose = (hb[0]["cx"], hb[0]["cy"], hb[0]["h"])
        scale_delta = abs(math.log(a_pose[2] / max(1e-6, b_pose[2])))
        dist = math.hypot((a_pose[0] - b_pose[0]) * asp, a_pose[1] - b_pose[1])
        bare = max(uncovered_rim(a_pose, b_pose, asp), uncovered_rim(b_pose, a_pose, asp))
        good = max(0.0, 1.0 - scale_delta / 1.0) * max(0.0, 1.0 - dist / 1.1) * max(0.0, 1.0 - bare / 0.25)
        return {
            "kind": "heads",
            "a": list(a_pose),
            "b": list(b_pose),
            "scale_delta": round(scale_delta, 3),
            "dist": round(dist, 3),
            "bare_rim": bare,
            "good": round(good, 3),
        }

    da = detect_dark_disc(frame_a)
    db = detect_dark_disc(frame_b)
    if da and db:
        a_pose = (da["at"][0], da["at"][1], da["r"] * 2.0)
        b_pose = (db["at"][0], db["at"][1], db["r"] * 2.0)
        dist = math.hypot((a_pose[0] - b_pose[0]) * asp, a_pose[1] - b_pose[1])
        good = min(da["good"], db["good"]) * max(0.0, 1.0 - dist / 0.8)
        return {"kind": "discs", "a": list(a_pose), "b": list(b_pose), "dist": round(dist, 3), "good": round(good, 3)}
    return None


def assess_transition_suitability(
    requested: str,
    frame_a: np.ndarray,
    frame_b: np.ndarray,
    shot_a_dur: float,
    shot_b_dur: float,
    *,
    prev_a: np.ndarray | None = None,
    next_b: np.ndarray | None = None,
) -> dict[str, Any]:
    """Validate whether a requested cinematic transition fits the actual pictures; else fall back to `cut`."""
    kind = requested.lower().strip()
    luma_a = float(np.mean(cv2.cvtColor(frame_a, cv2.COLOR_BGR2GRAY)))
    luma_b = float(np.mean(cv2.cvtColor(frame_b, cv2.COLOR_BGR2GRAY)))
    std_a = float(np.std(cv2.cvtColor(frame_a, cv2.COLOR_BGR2GRAY)))
    std_b = float(np.std(cv2.cvtColor(frame_b, cv2.COLOR_BGR2GRAY)))

    if kind == "cut":
        return {"requested": kind, "chosen": "cut", "fits": True, "reason": "plain cut always safe"}
    if min(shot_a_dur, shot_b_dur) < 0.75:
        return {"requested": kind, "chosen": "cut", "fits": False, "reason": f"shot too short ({min(shot_a_dur, shot_b_dur):.2f}s < 0.75s)"}
    if min(std_a, std_b) < 6.0:
        return {"requested": kind, "chosen": "cut", "fits": False, "reason": "near-blank/flat frame beside cut"}

    if kind == "match_cut":
        m = measure_pair_match(frame_a, frame_b)
        if m and m["good"] >= 0.42 and m.get("bare_rim", 0.0) <= BARE_RIM_LIMIT * 2.5:
            return {"requested": kind, "chosen": "match_cut", "fits": True, "reason": f"{m['kind']} match good={m['good']:.2f}", "match": m}
        return {"requested": kind, "chosen": "cut", "fits": False, "reason": f"no reliable match anchor (score={m['good']:.2f})" if m else "no match anchor detected"}

    if kind == "whip":
        if prev_a is not None and next_b is not None:
            va = motion_vector_summary(prev_a, frame_a)
            vb = motion_vector_summary(frame_b, next_b)
            aligned = (va["vx"] * vb["vx"] + va["vy"] * vb["vy"]) > 0.0
            if va["mag"] >= 0.8 and vb["mag"] >= 0.8 and aligned:
                return {"requested": kind, "chosen": "whip", "fits": True, "reason": f"aligned camera motion mag=({va['mag']:.2f},{vb['mag']:.2f})"}
            return {"requested": kind, "chosen": "cut", "fits": False, "reason": f"insufficient or opposing motion (va={va}, vb={vb})"}
        return {"requested": kind, "chosen": "cut", "fits": False, "reason": "motion frames unavailable for whip verification"}

    if kind == "film_burn":
        if luma_a > 195.0 or luma_b > 195.0:
            return {"requested": kind, "chosen": "cut", "fits": False, "reason": "bright highlight frame would clip under film burn"}
        if abs(luma_a - luma_b) < 8.0:
            return {"requested": kind, "chosen": "cut", "fits": False, "reason": "minimal scene change does not motivate burn"}
        return {"requested": kind, "chosen": "film_burn", "fits": True, "reason": f"motivated luminance shift ({luma_a:.0f}->{luma_b:.0f})"}

    if kind == "dissolve":
        if abs(luma_a - luma_b) > 130.0:
            return {"requested": kind, "chosen": "cut", "fits": False, "reason": "extreme luma swing causes grey veil in dissolve"}
        return {"requested": kind, "chosen": "dissolve", "fits": True, "reason": "compatible tonal range for gentle dissolve"}

    return {"requested": kind, "chosen": "cut", "fits": False, "reason": f"unsupported transition '{kind}'"}


def ration_transitions(decisions: list[dict[str, Any]], *, max_fancy_ratio: float = 0.35) -> list[dict[str, Any]]:
    """Keep fancy transitions rare and spaced apart (adapted from Eisencut `director._ration`)."""
    out = [dict(d) for d in decisions]
    fancy_idx = [i for i, d in enumerate(out) if d.get("chosen") not in {None, "cut"}]
    budget = max(1, int(round(max_fancy_ratio * max(1, len(out))))) if fancy_idx else 0
    kept: set[int] = set()
    # Greedily keep highest-priority non-adjacent transitions up to budget.
    for idx in sorted(fancy_idx, key=lambda i: -float((out[i].get("match") or {}).get("good", 0.5))):
        if len(kept) >= budget:
            break
        if (idx - 1) in kept or (idx + 1) in kept:
            continue
        kept.add(idx)
    for idx in fancy_idx:
        if idx not in kept:
            out[idx]["chosen"] = "cut"
            out[idx]["reason"] = f"rationed ({out[idx]['reason']})"
    return out


def audit_transition_frames(frames_bgr: list[np.ndarray]) -> dict[str, Any]:
    """Measure blank-frame runs, contrast veil collapse, and sudden edge pops (mirrors `transition_lab.py`)."""
    if len(frames_bgr) < 4:
        return {"blank_run": 0, "veil": 1.0, "pop": 0.0, "passed": True}
    grays = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames_bgr]).astype(np.float32) / 255.0
    stds = grays.std(axis=(1, 2))
    lumas = grays.mean(axis=(1, 2))
    base = max(1e-4, float(min(stds[:2].mean(), stds[-2:].mean())))
    diffs = np.abs(np.diff(grays, axis=0)).mean(axis=(1, 2))
    blanks = [bool(s < 0.02 and (l > 0.90 or l < 0.03)) for s, l in zip(stds, lumas)]
    blank_run = max((len(list(g)) for v, g in groupby(blanks) if v), default=0)
    mid_ratios = [float(s / base) for s, l in zip(stds, lumas) if 0.12 < l < 0.85]
    veil = min(mid_ratios) if mid_ratios else 1.0
    ends = [float(diffs[0]), float(diffs[-1])]
    pop = max(ends) / (float(np.median(diffs)) + 0.01)
    passed = blank_run <= 2 and veil >= 0.35 and pop <= 3.0
    return {
        "blank_run": int(blank_run),
        "veil": round(float(veil), 3),
        "pop": round(float(pop), 2),
        "passed": passed,
    }
