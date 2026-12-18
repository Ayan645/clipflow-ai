"""Optional, local reference evidence. No changes are applied to an edit."""
from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import subprocess

import cv2
import numpy as np
import yaml

from clipflow.core.hardware import detect_hardware
from clipflow.core.reference_dna import analyze_reference_video
from clipflow.services.ingestion import compute_file_sha256, staged_file
from clipflow.services.trailer import music_accents


VERSION = 2


def _detect_shot_candidates(video: Path, window_dur: float, fallback_boundaries: list[float]) -> tuple[list[float], list[dict], str]:
    """Use installed PySceneDetect (BSD-3-Clause) when available and flag transient exposure flashes."""
    try:
        from scenedetect import ContentDetector, detect

        scenes = detect(str(video), ContentDetector(threshold=27.0), end_time=window_dur)
        raw_cuts = [round(float(s[1].seconds), 3) for s in scenes[:-1] if 0.15 < float(s[1].seconds) < window_dur - 0.15]
        detector_note = "PySceneDetect ContentDetector(27.0) (BSD-3-Clause)"
    except Exception:
        raw_cuts = [t for t in fallback_boundaries[1:-1] if 0.15 < t < window_dur - 0.15]
        detector_note = "FFmpeg scene score >0.23 fallback"

    # Distinguish brief single-beat exposure flashes (same framing before & after spike) from real shot cuts.
    real_cuts: list[float] = []
    flash_events: list[dict] = []
    cap = cv2.VideoCapture(str(video))
    try:
        def _small_gray(ts: float) -> np.ndarray | None:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, min(window_dur - 0.02, ts)) * 1000.0)
            ok, frm = cap.read()
            if not ok or frm is None:
                return None
            return cv2.cvtColor(cv2.resize(frm, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)

        for ct in sorted(set(raw_cuts)):
            g_pre = _small_gray(ct - 0.16)
            g_hit = _small_gray(ct)
            g_post = _small_gray(ct + 0.16)
            if g_pre is not None and g_hit is not None and g_post is not None:
                l_pre = float(np.mean(g_pre))
                l_hit = float(np.mean(g_hit))
                l_post = float(np.mean(g_post))
                same_shot = float(np.mean(cv2.absdiff(g_pre, g_post))) < 14.0
                if same_shot and (l_hit - max(l_pre, l_post) >= 10.0):
                    flash_events.append({"t_sec": ct, "kind": "exposure_flash", "delta_luma": round(l_hit - max(l_pre, l_post), 1)})
                    continue
            real_cuts.append(ct)
    finally:
        cap.release()

    return [0.0, *real_cuts, round(window_dur, 3)], flash_events, detector_note


def _encode(data) -> bytes:
    return json.dumps(data, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _cache(cache_dir: Path, stage: str, request: dict, build) -> tuple[dict, bool]:
    key = _digest(_encode([VERSION, stage, request]))
    path = cache_dir / f"{stage}-{key}.json"
    try:
        stored = json.loads(path.read_bytes())
        payload = stored["payload"]
        if stored["key"] == key and stored["checksum"] == _digest(_encode(payload)):
            return payload, True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    payload = build()
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with staged_file(cache_dir, ".json") as tmp:
        tmp.write_bytes(_encode({"key": key, "payload": payload, "checksum": _digest(_encode(payload))}))
        tmp.replace(path)
    return payload, False


def _score_observation(score: Path, at: float, end: float, cuts: list[float], hardware: str) -> dict:
    coverage_start = max(0.0, at)
    duration = end - coverage_start
    if duration <= 0:
        return {"status": "unavailable", "reason": "Aligned score begins after the analysis window"}
    rate = 16000
    ffmpeg = detect_hardware(hardware).ffmpeg_path
    try:
        subprocess_result = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
             "-ss", str(max(0.0, -at)), "-i", str(score), "-t", str(duration),
             "-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-f", "s16le", "pipe:1"],
            check=True, capture_output=True, timeout=30,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return {"status": "unavailable", "reason": "Aligned score audio could not be decoded"}
    pcm = np.frombuffer(subprocess_result.stdout, dtype="<i2").astype(np.float32) / 32768
    if not len(pcm):
        return {"status": "unavailable", "reason": "Aligned score does not overlap the analysis window"}
    coverage_end = min(end, coverage_start + len(pcm) / rate)
    accents = [round(coverage_start + t, 3) for t in music_accents(pcm)]
    offsets = []
    for cut in cuts:
        if not accents or not coverage_start <= cut < coverage_end:
            continue
        index = bisect_right(accents, cut)
        nearest = min(accents[max(0, index - 1):index + 1], key=lambda t: abs(t - cut))
        offsets.append({"cut_sec": cut, "accent_sec": nearest, "cut_minus_accent_ms": round((cut - nearest) * 1000)})
    return {"status": "sampled", "method": "trailer.music_accents spectral onset candidates",
            "score_coverage_sec": [coverage_start, round(coverage_end, 3)],
            "accent_candidates_sec": accents, "cut_offsets": offsets}


def build_profile(
    raw: dict,
    source_sha256: str,
    score: dict | None = None,
    *,
    boundary_override: list[float] | None = None,
    flash_events: list[dict] | None = None,
    boundary_method: str | None = None,
) -> dict:
    """Organize detector output into a compact card and source-time shot details."""
    measured = raw["measured"]
    estimated = raw["estimated"]
    data = raw["timeline_inputs"]
    times = boundary_override if boundary_override is not None else data["boundaries_sec"]
    shots = [
        {"id": i + 1, "start_sec": start, "end_sec": end, "duration_sec": round(end - start, 3),
         "color_samples": [], "face_detection_samples": [], "motion_samples": [], "text_region_samples": []}
        for i, (start, end) in enumerate(zip(times, times[1:]))
    ]

    def shot_at(t):
        return shots[bisect_right(times, t) - 1] if times[0] <= t < times[-1] else None

    detected_boxes = []
    for sample in data["frame_samples"]:
        shot = shot_at(sample["requested_sec"])
        if shot is None:
            continue
        shot["color_samples"].append({key: value for key, value in sample.items() if key != "face_boxes_xywh"})
        boxes = sample["face_boxes_xywh"]
        if boxes is not None:
            shot["face_detection_samples"].append({"requested_sec": sample["requested_sec"], "boxes_xywh": boxes})
            detected_boxes.extend(boxes)
    for sample in estimated["motion"]:
        shot = shot_at(sample["t"])
        if shot is not None and sample["from_sec"] >= shot["start_sec"]:
            shot["motion_samples"].append(sample)
    for sample in estimated["samples"]:
        shot = shot_at(sample["t"])
        if shot is not None and sample["ocr_succeeded"]:
            regions = [{key: value for key, value in line.items() if key != "text"} for line in sample["lines"]]
            shot["text_region_samples"].append({"requested_sec": sample["t"], "regions": regions})

    audio = None
    if measured["audio_rms_db"] is not None:
        audio = {"rms_dbfs": measured["audio_rms_db"], "crest_db": measured["audio_crest_db"],
                 "block_dbfs_p10_p50_p90": data["audio_block_dbfs_p10_p50_p90"]}
    score = score or {"status": "unavailable", "reason": "No separate, explicitly aligned score supplied"}
    coverage = {field: sum(bool(shot[field]) for shot in shots) for field in (
        "color_samples", "face_detection_samples", "motion_samples", "text_region_samples"
    )}
    card = {
        "seconds_analyzed": times[-1],
        "shot_count": len(shots),
        "median_shot_sec": round(median(shot["duration_sec"] for shot in shots), 3),
        "frame_size": [measured["width"], measured["height"]],
        "detected_face_median_height_ratio": round(median(box[3] for box in detected_boxes), 3) if detected_boxes else None,
        "caption_like_text_estimate": {
            "status": estimated["caption_evidence"], "sampled_word_count": estimated["approximate_words"],
            "center_y": estimated["caption_center_y"], "height_ratio": estimated["caption_height"],
        },
        "color_sample_means": {key: measured[key] for key in (
            "mean_luma_255", "mean_saturation_255", "mean_warmth_r_minus_b", "mean_tonal_contrast"
        )},
        "audio_dynamics": audio,
        "music_alignment_status": score["status"],
        "shots_with_samples": coverage,
        "flash_candidate_count": len(flash_events or []),
    }
    return {
        "version": VERSION, "source_sha256": source_sha256, "timing": "source_relative_seconds",
        "card": card,
        "provenance": {
            "boundaries": boundary_method or "FFmpeg scene score >0.23 on scaled frames; detected boundaries are candidates",
            "color": "OpenCV sampled grayscale, HSV saturation and channel statistics",
            "faces": "OpenCV frontal Haar detections in normalized image coordinates, not identities",
            "motion": "OpenCV sparse flow with robust affine fit; camera and subject motion are not separated",
            "text": "Tesseract English OCR boxes and brightest-pixel RGB estimates; text may be part of the scene",
            "audio": "FFmpeg mono 8 kHz PCM, sample RMS, crest and 200 ms RMS percentiles",
            "frame_times": "Requested OpenCV sampling times; shot boundary times use FFmpeg PTS",
        },
        "shots": shots,
        "flash_candidates": list(flash_events or []),
        "music_alignment": score,
        "ai_interpretations": [],
        "unknown": ["cut motivation", "exact font and glyph colors", "camera rig", "music meter", "grading recipe"],
    }


def _estimate_tokens(text: str) -> int:
    ascii_n = sum(ch.isascii() for ch in text)
    return int(ascii_n / 4 + (len(text) - ascii_n) * 0.75) + 1


def render_videomd(profile: dict) -> str:
    """Render a VIDEO.md-style progressive-disclosure card & shot timeline (measured vs ~inferred)."""
    card = profile["card"]
    color = card.get("color_sample_means") or {}
    audio = card.get("audio_dynamics")
    text_est = card.get("caption_like_text_estimate") or {}
    align = profile.get("music_alignment") or {}
    offsets = {round(item["cut_sec"], 3): item["cut_minus_accent_ms"] for item in (align.get("cut_offsets") or [])}

    timeline_lines = []
    for shot in profile.get("shots") or []:
        parts = [f"s{shot['id']:02d} {shot['start_sec']:.3f}-{shot['end_sec']:.3f} ({shot['duration_sec']:.2f}s)"]
        if shot["color_samples"]:
            color_parts = []
            lumas = [s["luma_255"] for s in shot["color_samples"] if "luma_255" in s]
            if lumas:
                color_parts.append(f"luma={sum(lumas) / len(lumas):.0f}")
            warmths = [s["warmth_r_minus_b"] for s in shot["color_samples"] if "warmth_r_minus_b" in s]
            if warmths:
                color_parts.append(f"warmth={sum(warmths) / len(warmths):+.0f}")
            if color_parts:
                parts.append(" ".join(color_parts))
        if shot["face_detection_samples"]:
            n_f = max((len(s.get("boxes_xywh") or []) for s in shot["face_detection_samples"]), default=0)
            parts.append(f"faces={n_f}")
        if shot["motion_samples"]:
            flows = [s["median_flow_px"] for s in shot["motion_samples"] if "median_flow_px" in s]
            if flows:
                parts.append(f"flow~={median(flows):.1f}px")
        if shot["text_region_samples"]:
            n_t = max((len(s.get("regions") or []) for s in shot["text_region_samples"]), default=0)
            if n_t:
                parts.append(f"text_boxes~={n_t}")
        if round(shot["start_sec"], 3) in offsets:
            parts.append(f"beat_off={offsets[round(shot['start_sec'], 3)]:+d}ms")
        timeline_lines.append(" | ".join(parts))

    body_lines = [
        "# Reference Video Profile (ClipFlow VIDEO.md Prototype)",
        "",
        "Measured keys omit `~`; inferred/estimated detector keys end with `~`.",
        "",
        "## Overview",
        f"- Window: {card['seconds_analyzed']}s · {card['shot_count']} shot(s) · median {card['median_shot_sec']}s · {card['frame_size'][0]}×{card['frame_size'][1]}",
        f"- Color means: luma {color.get('mean_luma_255')}, sat {color.get('mean_saturation_255')}, warmth {color.get('mean_warmth_r_minus_b')}, contrast {color.get('mean_tonal_contrast')}",
        f"- Text~: {text_est.get('status')}" + (f" (center_y={text_est.get('center_y')}, words~={text_est.get('sampled_word_count')})" if text_est.get("center_y") is not None else ""),
        f"- Audio: {audio['rms_dbfs']} dBFS RMS, crest {audio['crest_db']} dB, p10/p50/p90={audio['block_dbfs_p10_p50_p90']}" if audio else "- Audio: unavailable",
        f"- Music sync: {align.get('status')}" + (f" ({len(align.get('cut_offsets') or [])} aligned cut offsets)" if align.get("status") == "sampled" else ""),
        f"- Flash candidates separated from cuts: {len(profile.get('flash_candidates') or [])}",
        "",
        "```videomd-timeline",
        *timeline_lines,
        "```",
        "",
        f"## Unknown / Deferred\n- " + "\n- ".join(profile.get("unknown") or []),
    ]
    body = "\n".join(body_lines).strip()
    meta = {
        "format": "videomd",
        "version": 1,
        "source_sha256": profile["source_sha256"],
        "shot_count": card["shot_count"],
        "median_shot_sec": card["median_shot_sec"],
        "music_alignment_status": card["music_alignment_status"],
        "ai_interpretations": len(profile.get("ai_interpretations") or []),
        "chars": len(body),
        "approx_tokens": _estimate_tokens(body),
    }
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000).strip()
    return f"---\n{fm}\n---\n\n{body}\n"


def scan_with_rust_cli(
    video: Path,
    *,
    seconds: float = 30.0,
    cache_dir: Path | None = None,
    score: Path | None = None,
    score_at: float = 0.0,
    output_format: str = "json",
) -> dict | str | None:
    """Invoke the compiled `clipflow-scan` Rust CLI for low-RAM reference scans; None if absent."""
    repo_root = Path(__file__).resolve().parents[3]
    binary = repo_root / "rust" / "target" / "release" / "clipflow-scan"
    if not binary.is_file():
        return None
    if output_format not in {"json", "videomd", "card"}:
        raise ValueError(f"Unsupported output_format: {output_format}")
    cmd = [str(binary), str(video), "--seconds", str(float(seconds)), "--format", output_format]
    if cache_dir is not None:
        cmd.extend(["--cache-dir", str(cache_dir)])
    if score is not None:
        cmd.extend(["--score", str(score), "--score-at", str(float(score_at))])
    res = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    if output_format == "videomd":
        return res.stdout
    return json.loads(res.stdout)


def inspect_reference(
    video: Path, cache_dir: Path, *, seconds: float = 30.0, hardware: str = "auto",
    score: Path | None = None, score_at: float = 0.0,
) -> tuple[dict, dict]:
    """Return an evidence profile and cache status. The optional score starts at score_at."""
    if not math.isfinite(seconds) or not 1 <= seconds <= 90 or not math.isfinite(score_at):
        raise ValueError("Duration must be 1–90 seconds and the score offset must be finite")
    source_sha = compute_file_sha256(video)
    request = {"source": source_sha, "seconds": seconds, "hardware": hardware}
    raw, observations_hit = _cache(cache_dir, "observations", request, lambda: analyze_reference_video(
        video, hardware_profile=hardware, max_analysis_sec=seconds, include_timeline_inputs=True
    ))
    score_key = {"sha256": compute_file_sha256(score), "at": score_at} if score is not None else None

    def profile():
        window_dur = float(raw["timeline_inputs"]["boundaries_sec"][-1])
        times, flashes, method = _detect_shot_candidates(video, window_dur, raw["timeline_inputs"]["boundaries_sec"])
        alignment = _score_observation(score, score_at, times[-1], times[1:-1], hardware) if score else None
        return build_profile(raw, source_sha, alignment, boundary_override=times, flash_events=flashes, boundary_method=method)

    result, profile_hit = _cache(cache_dir, "profile", dict(request, score=score_key), profile)
    return result, {"observations_hit": observations_hit, "profile_hit": profile_hit}
