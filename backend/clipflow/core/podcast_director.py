"""Plan sustained, pause-aligned shots from local face landmarks and audio activity."""


from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from clipflow.core.graphics_timeline import EditorialEvent, MotionKeyframe, MotionTrack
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
    wide_framing_mode: str = "auto"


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


def _plan_camera_events(
    shots: list[PodcastShot],
    samples: list[Any],
    wide_framing_mode: str,
) -> list[EditorialEvent]:
    """Build generic speaker-driven MotionTrack camera events for wide shots without idle drift."""
    events: list[EditorialEvent] = []
    for shot in shots:
        dur = max(0.05, shot.out_end - shot.out_start)
        if shot.shot_type != "wide_twoshot":
            continue
        shot_samples = [
            (float(t), bool(voiced), faces)
            for t, voiced, faces in samples
            if shot.out_start <= float(t) < shot.out_end and faces
        ]
        # Compute neutral midpoint between visible faces
        all_two = [faces for _, _, faces in shot_samples if len(faces) >= 2]
        if all_two:
            mid_x = float(np.median([0.5 * (f[0][0] + f[-1][0]) for f in all_two]))
        else:
            mid_x = float(shot.cx)
        mid_x = max(0.25, min(0.75, round(mid_x, 4)))

        x_keys: list[MotionKeyframe] = [MotionKeyframe(time=0.0, value=mid_x)]
        blur_keys: list[MotionKeyframe] = [MotionKeyframe(time=0.0, value=0.0)]
        cur_x = mid_x
        last_rack_rel = -1.0

        if wide_framing_mode == "kinetic_rack" and dur >= 1.4:
            for t, voiced, faces in shot_samples:
                rel_t = t - shot.out_start
                if rel_t < 0.35 or rel_t > dur - 0.85 or (rel_t - last_rack_rel) < 1.25:
                    continue
                if not voiced:
                    continue
                if len(faces) >= 2:
                    left_f, right_f = faces[0], faces[-1]
                    dom = left_f if left_f[3] >= right_f[3] else right_f
                    if dom[3] < 0.025:
                        continue
                    target_x = float(dom[0])
                else:
                    target_x = float(faces[0][0])
                target_x = max(0.24, min(0.76, round(target_x, 4)))
                if abs(target_x - cur_x) < 0.14:
                    continue

                hold_t = round(max(x_keys[-1].time + 0.01, rel_t), 4)
                settle_t = round(min(dur, hold_t + 0.55), 4)
                if settle_t <= hold_t + 0.15:
                    continue
                peak_t = round(hold_t + (settle_t - hold_t) * 0.50, 4)
                blur_peak = round(min(9.0, max(3.0, abs(target_x - cur_x) * 14.0)), 2)

                if hold_t > x_keys[-1].time + 0.005:
                    x_keys.append(MotionKeyframe(time=hold_t, value=cur_x))
                x_keys.append(MotionKeyframe(time=settle_t, value=target_x, easing="in_out_cubic"))

                if hold_t > blur_keys[-1].time + 0.005:
                    blur_keys.append(MotionKeyframe(time=hold_t, value=0.0))
                blur_keys.append(MotionKeyframe(time=peak_t, value=blur_peak, easing="out_cubic"))
                blur_keys.append(MotionKeyframe(time=settle_t, value=0.0, easing="out_cubic"))

                cur_x = target_x
                last_rack_rel = rel_t

        scale_keys: list[MotionKeyframe] = [MotionKeyframe(time=0.0, value=1.0)]
        if wide_framing_mode in {"kinetic_rack", "editorial_stage"} and dur >= 5.5:
            scale_keys.append(MotionKeyframe(time=round(dur * 0.85, 4), value=1.04, easing="in_out_cubic"))

        tracks = [
            MotionTrack(property="x", keys=x_keys),
            MotionTrack(property="scale", keys=scale_keys),
            MotionTrack(property="blur_px", keys=blur_keys),
        ]
        events.append(
            EditorialEvent(
                kind="camera",
                start=shot.out_start,
                end=shot.out_end,
                decision=f"{wide_framing_mode}:{shot.shot_type}",
                reason=shot.reason,
                motion=tracks,
                payload={"wide_mode": wide_framing_mode},
            )
        )
    return events


def plan_podcast_camera_shots(
    video_path: Path,
    keep_segments: list[Any],
    words_remapped: list[dict[str, Any]],
    framing: dict[str, Any],
    *,
    crop_mode: str = "auto_podcast_director",
    out_duration: float,
    wide_framing_mode: str = "auto",
) -> dict[str, Any]:
    """Generate a motivated, pause-snapped shot EDL and persistent banner metadata."""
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
    samples = framing.get("speaker_samples", [])
    # Each observation has a source face box, landmark lip motion and an audio activity gate.
    # Majority across a short look-ahead window suppresses isolated nods or silent mouthing.
    def classify(index):
        votes = []
        for _, voiced, faces in samples[index:index+max(3,round(1.2/dt))]:
            if not voiced or not 1 <= len(faces) <= 2:
                continue
            if len(faces)==1:
                if faces[0][3] >= .035:
                    votes.append(("single_closeup",faces[0]))
                continue
            left,right = faces
            winner = 0 if left[3] > right[3] else 1
            if max(left[3],right[3]) >= .028 and max(left[3],right[3]) > 1.8*min(left[3],right[3])+.008:
                votes.append((("left_closeup","right_closeup")[winner],faces[winner]))
        for name in ("left_closeup","right_closeup","single_closeup"):
            matches = [face for label,face in votes if label==name]
            if len(matches)>=2 and len(matches)>=.75*len(votes):
                return name,float(np.median([f[0] for f in matches]))
        return "wide_twoshot",.5

    state,cx = classify(0)
    start = 0.
    shots = []
    def append(end):
        reason = ("Insufficient unique voiced mouth evidence; retain both subjects" if state == "wide_twoshot"
                  else "Sustained lip activity during audible speech")
        shots.append(PodcastShot(start, end, state, cx, 1.0, 1.0, 1.0, reason, wide_framing_mode=wide_framing_mode))
    for idx,(t,_,_) in enumerate(samples):
        new_state,new_cx = classify(idx)
        if state==new_state or t-start<2.8 or out_duration-t<1.4:
            continue
        cut = _snap_to_word_pause(t,words_remapped,start+2.4,out_duration-1.0)
        # Switch only beside an actual pause or end of sentence.
        if not any(abs(w["end"]-cut)<.13 and (w["word"].endswith((".","!","?",",")) or
               (k+1<len(words_remapped) and words_remapped[k+1]["start"]-w["end"]>.10))
               for k,w in enumerate(words_remapped)):
            continue
        append(cut)
        start,state,cx=cut,new_state,new_cx
    append(out_duration)
    faces = [f for _,_,group in samples for f in group]
    camera_events = _plan_camera_events(shots, samples, wide_framing_mode)
    return {
        "banner": banner_info,
        "crop_bottom_limit": 1.0,
        "shots": shots,
        "speaker_samples": samples,
        "face_centers": [
            (
                float(np.median([f[0] for f in group])),
                float(np.median([f[1] for f in group])),
                float(np.median([f[2] for f in group])),
            )
            for group in ([f for f in faces if f[0] < 0.5], [f for f in faces if f[0] >= 0.5])
            if group
        ],
        "wide_framing_mode": wide_framing_mode,
        "camera_events": camera_events,
        "mode_used": "auto_podcast_director",
    }
