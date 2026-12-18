"""Inspect a rendered clip against its clean plate and word timeline. Print JSON evidence."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import shutil

from clipflow.core.browser_graphics import render_environment

import cv2
import numpy as np

from edit_timeline import load_revision
from clipflow.core.graphics_qc import sample_faces
from clipflow.core.typography import group_semantic_phrases


def streams(path):
    return json.loads(subprocess.check_output([
        shutil.which("ffprobe"), "-v", "error", "-show_streams", "-of", "json", str(path.resolve(strict=True))
    ], env=render_environment()))["streams"]


def audio_envelope(path, start, duration):
    raw = subprocess.check_output([
        shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-ss", str(start), "-t", str(duration),
        "-i", str(path.resolve()), "-vn", "-ac", "1", "-ar", "8000", "-f", "f32le", "pipe:1"],
        env=render_environment())
    samples = np.frombuffer(raw, dtype="<f4")
    blocks = samples[:len(samples)//80*80].reshape(-1,80)
    return np.sqrt(np.mean(blocks**2, axis=1))


def measured_audio_lag(plate, composite, duration, plate_offset):
    """Compare amplitude envelopes in three bounded windows, ignoring ambiguous/tonal matches."""
    lags = []
    window = min(duration, 4.)
    for t in sorted({round((duration-window)*frac, 2) for frac in (.1,.5,.9)}):
        a = audio_envelope(plate, plate_offset+t, window)
        b = audio_envelope(composite, t, window)
        n = min(len(a),len(b))
        margin = min(50,n//5)
        if margin < 5:
            continue
        scores = []
        ref = a[margin:n-margin]
        if np.std(ref) < .012:
            continue
        for lag in range(-margin,margin+1):
            other = b[margin+lag:n-margin+lag]
            corr = np.corrcoef(ref, other)[0,1] if np.std(other) > .008 else 0.
            scores.append(corr)
        best = int(np.argmax(scores))
        rivals = [score for idx,score in enumerate(scores) if abs(idx-best)>4]
        if rivals and scores[best] > .75 and scores[best]-max(rivals) > .05:
            lags.append(round((best-margin)*.01, 3))
    return lags


def frame_delta(base, out, index, offset):
    for cap, frame in [(base, index+offset), (out,index)]:
        cap.set(cv2.CAP_PROP_POS_FRAMES,frame)
    ok_a, a = base.read()
    ok_b, b = out.read()
    if not ok_a or not ok_b or a.shape != b.shape:
        raise ValueError(f"Cannot compare frame {index}.")
    delta = cv2.absdiff(a,b).max(axis=2)
    delta[:int(a.shape[0]*.25)] = 0
    return b, delta


def inspect(plate, composite, timeline, clip_detail=None, expect_motion=False, source=None):
    tracks = streams(composite)
    video = next(s for s in tracks if s["codec_type"] == "video")
    audio = next((s for s in tracks if s["codec_type"] == "audio"), None)
    fps = float(Fraction(video["avg_frame_rate"]))
    n = int(video["nb_frames"])
    reference = next(s for s in streams(plate) if s["codec_type"] == "video")
    issues = []
    plate_offset = round(timeline.plate_offset_sec*fps)
    expected_frames = round(timeline.plate_duration_sec*fps) if timeline.plate_duration_sec else int(reference["nb_frames"])
    if n != expected_frames or any(video[k] != reference[k] for k in ("width", "height", "avg_frame_rate")):
        issues.append("Plate and composite geometry, cadence or frame count differs.")
    skew = None
    lags = []
    if audio:
        v0, a0 = float(video.get("start_time", 0)), float(audio.get("start_time", 0))
        skew = max(abs(v0-a0), abs(v0+float(video["duration"])-a0-float(audio["duration"])))
        if skew > max(.05, 1/fps):
            issues.append("Audio and video stream endpoints differ by more than the tolerance.")
        if any(s["codec_type"] == "audio" for s in streams(plate)):
            lags = measured_audio_lag(plate, composite, float(video["duration"]), timeline.plate_offset_sec)
            if any(abs(lag) > max(.05, 1/fps) for lag in lags):
                issues.append("Decoded audio events are shifted relative to the plate.")
    elif any(s["codec_type"] == "audio" for s in streams(plate)):
        issues.append("Missing audio stream.")
    groups = group_semantic_phrases([w.model_dump() for w in timeline.captions_override])
    base, out = cv2.VideoCapture(str(plate)), cv2.VideoCapture(str(composite))
    checks = []
    try:
        for g in groups:
            idx = min(n-1, math.ceil((g["start"] + g["end"])*.5*fps))
            b, diff = frame_delta(base, out, idx, plate_offset)
            h,w = b.shape[:2]
            delta = diff > 28
            if expect_motion and g["end"] - g["start"] >= .25:
                first = math.ceil(g["start"]*fps)
                last = min(n-1,first+max(1,round(fps*.13)))
                _, early = frame_delta(base,out,first,plate_offset)
                _, late = frame_delta(base,out,last,plate_offset)
                if np.count_nonzero(cv2.absdiff(early,late)>35) < .0005*h*w:
                    issues.append(f"Caption entrance appears stationary at frame {first}.")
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
            for left, top, right, bottom in sample_faces(plate, [(idx+plate_offset)/fps]):
                region = delta[int(top*h):math.ceil(bottom*h), int(left*w):math.ceil(right*w)]
                face_fractions.append(round(float(region.mean()), 3))
                if face_fractions[-1] > .10:
                    issues.append(f"Caption covers a detected face at frame {idx}.")
                if min(left,top,1-right,1-bottom) < .01:
                    issues.append(f"Face touches the plate edge at frame {idx}; review framing.")
            if source and timeline.source_ranges and not face_fractions:
                offset = idx/fps
                for start, end in timeline.source_ranges:
                    if offset < end-start:
                        if list(sample_faces(source,[start+offset])):
                            issues.append(f"Source face missing from the clean plate at frame {idx}; review crop.")
                        break
                    offset -= end-start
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
    return dict(frames=n, fps=fps, stream_endpoint_skew_sec=skew, measured_audio_lags_sec=lags, sampled_captions=checks, issues=issues)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("plate", "composite", "timeline"):
        p.add_argument(name, type=Path)
    p.add_argument("--expect-motion", action="store_true", help="Check for visible caption entrances.")
    p.add_argument("--source", type=Path, help="Optional original source for checking a lost face after reframing.")
    p.add_argument("--clip-detail", type=Path, help="Optional GET /api/clips/{id} JSON with source-clock trims.")
    args = p.parse_args()
    result = inspect(args.plate, args.composite, load_revision(args.timeline).current,
                     json.loads(args.clip_detail.read_bytes()) if args.clip_detail else None, args.expect_motion, args.source)
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(result["issues"]))
