"""Plan sustained, pause-aligned shots from local face landmarks and audio activity."""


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
        # Gentle 1.0 -> 1.045 push on long closeups (> 6.5s) keeps eye engagement alive without jitter
        z_end = 1.045 if (state != "wide_twoshot" and (end - start) >= 6.5) else 1.0
        shots.append(PodcastShot(start, end, state, cx, 1.0, z_end, 1.0, reason))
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
    return {"banner":banner_info,"crop_bottom_limit":1.0,"shots":shots,
            "speaker_samples":samples,
            "face_centers":[(float(np.median([f[0] for f in group])),float(np.median([f[1] for f in group])),
                             float(np.median([f[2] for f in group]))) for group in
                            ([f for f in faces if f[0]<.5],[f for f in faces if f[0]>=.5]) if group],
            "mode_used":"auto_podcast_director"}
