"""Inspect a rendered clip against its clean plate and word timeline. Print JSON evidence."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess

import cv2
import numpy as np

from edit_timeline import load_revision
from clipflow.core.graphics_qc import sample_faces
from clipflow.core.typography import group_semantic_phrases


def streams(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path.resolve(strict=True))
    ]))["streams"]


def inspect(plate, composite, timeline, clip_detail=None):
    tracks = streams(composite)
    video = next(s for s in tracks if s["codec_type"] == "video")
    audio = next((s for s in tracks if s["codec_type"] == "audio"), None)
    fps = float(Fraction(video["avg_frame_rate"]))
    n = int(video["nb_frames"])
    reference = next(s for s in streams(plate) if s["codec_type"] == "video")
    issues = []
    if any(video[k] != reference[k] for k in ("width", "height", "nb_frames", "avg_frame_rate")):
        issues.append("Plate and composite geometry, cadence or frame count differs.")
    skew = None
    if audio:
        v0, a0 = float(video.get("start_time", 0)), float(audio.get("start_time", 0))
        skew = max(abs(v0-a0), abs(v0+float(video["duration"])-a0-float(audio["duration"])))
        if skew > max(.05, 1/fps):
            issues.append("Audio and video stream endpoints differ by more than the tolerance.")
    elif any(s["codec_type"] == "audio" for s in streams(plate)):
        issues.append("Missing audio stream.")
    groups = group_semantic_phrases([w.model_dump() for w in timeline.captions_override])
    base, out = cv2.VideoCapture(str(plate)), cv2.VideoCapture(str(composite))
    checks = []
    try:
        for g in groups:
            idx = min(n-1, math.ceil((g["start"] + g["end"])*.5*fps))
            for cap in (base, out):
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok_a, a = base.read()
            ok_b, b = out.read()
            if not ok_a or not ok_b or a.shape != b.shape:
                issues.append(f"Frame {idx} could not be compared.")
                continue
            h,w = a.shape[:2]
            delta = cv2.absdiff(a,b).max(axis=2) > 28
            # Exclude the opening title. Count all caption ink, including adaptive placements.
            delta[:int(h*.25)] = False
            # Ignore isolated codec residuals before measuring the bounds of rendered graphics.
            mask = cv2.medianBlur(delta.astype(np.uint8), 3)
            _, components, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
            keep = stats[:, cv2.CC_STAT_AREA] >= max(8, h*w*.00010)
            keep[0] = False
            delta = keep[components]
            ys, xs = np.nonzero(delta)
            if len(ys) < 15:
                issues.append(f"No visible caption difference at frame {idx}.")
                continue
            if xs.min() < .045*w or xs.max() > .955*w or ys.max() > .94*h:
                issues.append(f"Caption reaches a frame edge at {idx}.")
            face_fractions = []
            for left, top, right, bottom in sample_faces(plate, [idx/fps]):
                region = delta[int(top*h):math.ceil(bottom*h), int(left*w):math.ceil(right*w)]
                face_fractions.append(round(float(region.mean()), 3))
                if face_fractions[-1] > .10:
                    issues.append(f"Caption covers a detected face at frame {idx}.")
                if min(left,top,1-right,1-bottom) < .01:
                    issues.append(f"Face touches the plate edge at frame {idx}; review framing.")
            roi = b[ys.min():ys.max()+1, xs.min():xs.max()+1]
            rgb = roi[:,:,::-1].astype(np.float32)/255
            linear = np.where(rgb <= .04045, rgb/12.92, ((rgb+.055)/1.055)**2.4)
            lum = linear @ [.2126,.7152,.0722]
            lo, hi = np.percentile(lum, [10,95])
            ratio = round(float((hi+.05)/(lo+.05)),2)
            if ratio < 3:
                issues.append(f"Low caption-region contrast at frame {idx}.")
            checks.append(dict(frame=idx, changed_pixels=len(ys), region_contrast=ratio,
                               detected_face_coverage=face_fractions))
    finally:
        base.release()
        out.release()
    if clip_detail:
        for t in (clip_detail["trim_start_sec"], clip_detail["trim_end_sec"]):
            if any(w["start"]+.04 < t < w["end"]-.04 for w in clip_detail["source_words"]):
                issues.append(f"Trim at {t}s falls inside a transcribed word.")
    return dict(frames=n, fps=fps, stream_endpoint_skew_sec=skew, sampled_captions=checks, issues=issues)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("plate", "composite", "timeline"):
        p.add_argument(name, type=Path)
    p.add_argument("--clip-detail", type=Path, help="Optional GET /api/clips/{id} JSON with source-clock trims.")
    args = p.parse_args()
    result = inspect(args.plate, args.composite, load_revision(args.timeline).current,
                     json.loads(args.clip_detail.read_bytes()) if args.clip_detail else None)
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(result["issues"]))
