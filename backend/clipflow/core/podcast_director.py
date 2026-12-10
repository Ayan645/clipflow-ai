"""Content-aware rules-based podcast camera director (Research & Editorial Craft).

Encodes proven human podcast editing principles from NLE multi-cam workflows:
- Never trap two speakers in permanent split screen just because two faces appear.
- Cut on breath pauses / clause boundaries, never mid-sentence across speakers.
- Hold shots cleanly (>= 2.8s minimum) so viewers settle naturally.
- Use brief listener reaction shots inside long monologues (> 10s).
- Switch to clean wide two-shot during rapid back-and-forth or simultaneous talk.
- Automatically detect and crop above persistent sponsor lower-third banners.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from clipflow.core.reference_dna import detect_persistent_lower_banner


@dataclass(frozen=True)
class PodcastShot:
    out_start: float
    out_end: float
    shot_type: str  # "left_closeup" | "right_closeup" | "wide_twoshot" | "split_screen" | "single_closeup"
    cx: float
    zoom_start: float
    zoom_end: float
    crop_bottom_limit: float
    reason: str


def _snap_to_word_pause(
    target_t: float,
    words: list[dict[str, Any]],
    min_t: float,
    max_t: float,
    radius: float = 0.65,
) -> float:
    """Snap a planned camera cut cleanly to the nearest vocal pause / sentence end."""
    if not words:
        return round(max(min_t, min(max_t, target_t)), 3)
    best_t = target_t
    best_dist = 999.0
    for i, w in enumerate(words[:-1]):
        end_w = float(w.get("end", 0.0))
        nxt_s = float(words[i + 1].get("start", end_w))
        gap = nxt_s - end_w
        tok = str(w.get("word", "")).strip()
        is_clause_end = tok.endswith((".", "!", "?", ",", ";", ":"))
        if gap >= 0.08 or is_clause_end:
            # Slight +50ms natural editorial landing delay into breath
            cand = end_w + min(0.06, gap * 0.4)
            if min_t <= cand <= max_t:
                dist = abs(cand - target_t) - (0.22 if is_clause_end else 0.0) - min(0.2, gap * 0.4)
                if dist < best_dist and abs(cand - target_t) <= radius:
                    best_dist = dist
                    best_t = cand
    return round(max(min_t, min(max_t, best_t)), 3)


def plan_podcast_camera_shots(
    video_path: Path,
    keep_segments: list[Any],
    words_remapped: list[dict[str, Any]],
    framing: dict[str, Any],
    *,
    crop_mode: str = "auto_podcast_director",
    out_duration: float,
) -> dict[str, Any]:
    """Generate a motivated, pause-snapped shot EDL and persistent banner metadata."""
    cx_samples = framing.get("cx_samples") or [0.5]
    left_samples = framing.get("left_samples") or [0.28]
    right_samples = framing.get("right_samples") or [0.72]
    dual_ratio = float(framing.get("dual_speaker_ratio", 0.0))
    dt = float(framing.get("dt", 0.333))

    def _src_t_from_out(t_out: float) -> float:
        for ks in keep_segments:
            if ks.out_start <= t_out <= ks.out_end:
                return ks.src_start + (t_out - ks.out_start)
        return keep_segments[-1].src_end if keep_segments else t_out

    # Detect persistent sponsor lower-third banner at source clock
    banner_sample_ts = [
        _src_t_from_out(round(out_duration * frac, 2))
        for frac in (0.12, 0.35, 0.62, 0.88)
    ]
    banner_info = detect_persistent_lower_banner(video_path, banner_sample_ts)
    # Give 2% safety clearance above banner line (minimum 0.78 height preserved so closeups don't clip chin)
    crop_bottom_limit = (
        max(0.78, min(0.95, float(banner_info["banner_top_pct"]) - 0.015))
        if banner_info["detected"]
        else 1.0
    )

    if crop_mode == "split_screen" or (dual_ratio < 0.25 and crop_mode != "wide_twoshot"):
        avg_cx = round(float(np.median(cx_samples)), 4)
        shots = [
            PodcastShot(
                out_start=0.0,
                out_end=round(out_duration, 3),
                shot_type="split_screen" if crop_mode == "split_screen" else "single_closeup",
                cx=avg_cx,
                zoom_start=1.0,
                zoom_end=1.05 if crop_mode != "split_screen" and out_duration >= 5.0 else 1.0,
                crop_bottom_limit=crop_bottom_limit,
                reason="Single speaker or forced split layout",
            )
        ]
        return {
            "banner": banner_info,
            "crop_bottom_limit": crop_bottom_limit,
            "shots": shots,
            "mode_used": shots[0].shot_type,
        }

    # Measure left-speaker vs right-speaker upper-torso/face motion across keep timeline at 4 Hz
    left_med_x = float(np.median(left_samples))
    right_med_x = float(np.median(right_samples))
    if abs(right_med_x - left_med_x) < 0.22:
        left_med_x, right_med_x = 0.26, 0.74

    cap = cv2.VideoCapture(str(video_path))
    haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    left_box_y = (0.15, 0.45)
    right_box_y = (0.15, 0.45)
    activity_timeline: list[tuple[float, float, float]] = []  # (t_out, l_act, r_act)
    prev_small = None
    try:
        step = 0.25
        n_steps = max(2, int(out_duration / step))
        for i in range(n_steps):
            t_out = min(out_duration, i * step)
            src_t = _src_t_from_out(t_out)
            cap.set(cv2.CAP_PROP_POS_MSEC, src_t * 1000.0)
            ok, img = cap.read()
            if not ok or img is None:
                continue
            small = cv2.resize(img, (480, max(240, int(480 * img.shape[0] / max(1, img.shape[1])))))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            sh, sw = gray.shape[:2]

            if i in (0, n_steps // 2) and not haar.empty():
                for (fx, fy, fw, fh) in haar.detectMultiScale(gray, 1.12, 4, minSize=(22, 22)):
                    fcx = (fx + fw * 0.5) / sw
                    if abs(fcx - left_med_x) < 0.14:
                        left_box_y = (max(0.05, fy / sh), min(0.7, (fy + fh) / sh))
                    elif abs(fcx - right_med_x) < 0.14:
                        right_box_y = (max(0.05, fy / sh), min(0.7, (fy + fh) / sh))

            l_act = r_act = 0.0
            if prev_small is not None:
                # Focus strictly on tight lower-face / mouth-chin zone to avoid laptop/coffee fidgeting
                lx0 = max(0, int((left_med_x - 0.055) * sw))
                lx1 = min(sw, int((left_med_x + 0.055) * sw))
                rx0 = max(0, int((right_med_x - 0.055) * sw))
                rx1 = min(sw, int((right_med_x + 0.055) * sw))
                lh = max(0.06, left_box_y[1] - left_box_y[0])
                rh = max(0.06, right_box_y[1] - right_box_y[0])
                ly0 = int((left_box_y[0] + lh * 0.48) * sh)
                ly1 = int(min(crop_bottom_limit - 0.05, left_box_y[1] + lh * 0.12) * sh)
                ry0 = int((right_box_y[0] + rh * 0.48) * sh)
                ry1 = int(min(crop_bottom_limit - 0.05, right_box_y[1] + rh * 0.12) * sh)
                if lx1 > lx0 and ly1 > ly0:
                    l_act = float(np.mean(cv2.absdiff(gray[ly0:ly1, lx0:lx1], prev_small[ly0:ly1, lx0:lx1])))
                if rx1 > rx0 and ry1 > ry0:
                    r_act = float(np.mean(cv2.absdiff(gray[ry0:ry1, rx0:rx1], prev_small[ry0:ry1, rx0:rx1])))
            prev_small = gray
            activity_timeline.append((t_out, l_act, r_act))
    finally:
        cap.release()

    total_l = float(np.sum([x[1] for x in activity_timeline]))
    total_r = float(np.sum([x[2] for x in activity_timeline]))
    lead_default = "right_closeup" if total_r > total_l * 1.25 else "left_closeup"

    # Smooth 1.0s rolling mean activity to classify who drives each beat
    raw_beats: list[tuple[float, str]] = []
    for idx, (t_out, _, _) in enumerate(activity_timeline):
        lo = max(0, idx - 2)
        hi = min(len(activity_timeline), idx + 3)
        l_m = float(np.mean([activity_timeline[k][1] for k in range(lo, hi)]))
        r_m = float(np.mean([activity_timeline[k][2] for k in range(lo, hi)]))
        if idx < 6 and max(l_m, r_m) < 9.5 and dual_ratio >= 0.45:
            # Start cleanly on establishing shot or primary lead speaker instead of early mic fidget
            state = lead_default
        elif l_m > 5.0 and r_m > 5.0 and 0.72 <= (l_m / max(0.1, r_m)) <= 1.38:
            state = "wide_twoshot"
        elif r_m > l_m * 1.38 and r_m > 3.6:
            state = "right_closeup"
        elif l_m > r_m * 1.20 or l_m > 3.2:
            state = "left_closeup"
        else:
            state = raw_beats[-1][1] if raw_beats else lead_default
        raw_beats.append((t_out, state))

    # Collapse runs enforcing >= 2.8s breathing minimum (allow >= 1.6s tag at very end of clip)
    merged_shots: list[tuple[float, float, str, str]] = []
    if raw_beats:
        cur_s = 0.0
        cur_state = raw_beats[0][1]
        for t_out, st in raw_beats[1:]:
            if st != cur_state:
                min_hold = 2.8
                if t_out - cur_s >= min_hold and (out_duration - t_out >= 1.6):
                    cut_t = _snap_to_word_pause(t_out, words_remapped, cur_s + 2.2, out_duration - 1.4)
                    if cut_t - cur_s >= 2.2:
                        merged_shots.append((round(cur_s, 3), cut_t, cur_state, "Active speaker / exchange shift"))
                        cur_s = cut_t
                        cur_state = st
        merged_shots.append((round(cur_s, 3), round(out_duration, 3), cur_state, "Closing beat hold"))
    else:
        merged_shots = [(0.0, round(out_duration, 3), "left_closeup", "Single hold")]

    # Professional editorial rule: break up any long (> 11s) monologue hold with ONE intentional
    # listener reaction shot OR wide two-shot cutaway snapped to the nearest natural breath pause!
    refined: list[tuple[float, float, str, str]] = []
    for s0, s1, st, reason in merged_shots:
        dur = s1 - s0
        if dur >= 10.5 and st in {"left_closeup", "right_closeup"}:
            react_st = "right_closeup" if st == "left_closeup" else "left_closeup"
            mid_a = _snap_to_word_pause(s0 + dur * 0.42, words_remapped, s0 + 3.2, s1 - 5.2, radius=1.2)
            mid_b = _snap_to_word_pause(mid_a + 2.5, words_remapped, mid_a + 1.8, s1 - 2.6, radius=1.0)
            if mid_b - mid_a >= 1.6 and s1 - mid_b >= 2.6:
                refined.append((s0, mid_a, st, reason))
                refined.append((mid_a, mid_b, react_st, "Listener reaction cutaway on pause"))
                refined.append((mid_b, s1, st, "Return to active speaker after reaction"))
                continue
        refined.append((s0, s1, st, reason))

    # Build final PodcastShot list with restrained motivated zooms
    final_shots: list[PodcastShot] = []
    for idx, (s0, s1, st, reason) in enumerate(refined):
        if st == "right_closeup":
            cx = right_med_x
        elif st == "left_closeup":
            cx = left_med_x
        else:
            cx = 0.5
        dur = s1 - s0
        # Subtle slow push-in on long primary speaker holds; crisp steady frame on reaction/wide
        if st in {"left_closeup", "right_closeup"} and dur >= 4.0 and "reaction" not in reason.lower():
            z0 = 1.0
            z1 = 1.07 if idx % 2 == 0 else 1.05
        else:
            z0 = z1 = 1.0
        final_shots.append(
            PodcastShot(
                out_start=round(s0, 3),
                out_end=round(s1, 3),
                shot_type=st,
                cx=round(cx, 4),
                zoom_start=z0,
                zoom_end=z1,
                crop_bottom_limit=crop_bottom_limit,
                reason=reason,
            )
        )

    return {
        "banner": banner_info,
        "crop_bottom_limit": crop_bottom_limit,
        "shots": final_shots,
        "mode_used": "auto_podcast_director",
    }
