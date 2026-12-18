"""Reference Video Style DNA Analyzer (Research & Style Transfer System).

Inspects any authorized local reference video using FFmpeg, OpenCV, scene detection,
and audio envelope telemetry to extract objective visual/temporal Style DNA and
map supported traits into validated ClipFlow editing presets without fabricating
unrecoverable facts (such as exact proprietary font names or AE/Premiere plugins).
"""

from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
from typing import Any

import cv2
import numpy as np

from clipflow.core.reference_observations import inspect_bursts
from clipflow.core.effects import EffectsConfig
from clipflow.core.hardware import detect_hardware
from clipflow.core.sound_design import SoundDesignConfig


def detect_persistent_lower_banner(video_path: Path, sample_times: list[float]) -> dict[str, Any]:
    """Detect whether a persistent or rotating graphic banner occupies the lower ~25% of frame."""
    if not video_path.exists() or len(sample_times) < 2:
        return {"detected": False, "banner_top_pct": 1.0}
    cap = cv2.VideoCapture(str(video_path))
    frames: list[np.ndarray] = []
    try:
        for ts in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, ts) * 1000.0)
            ok, img = cap.read()
            if not ok or img is None:
                continue
            small = cv2.resize(img, (320, max(180, int(320 * img.shape[0] / max(1, img.shape[1])))))
            frames.append(small)
    finally:
        cap.release()

    if len(frames) < 2:
        return {"detected": False, "banner_top_pct": 1.0}

    h, _ = frames[0].shape[:2]
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]
    y_start = int(h * 0.72)
    y_end = h - 10
    hit_rows: list[int] = []
    for g in grays:
        best_y = None
        best_cov = 0.0
        for y in range(y_start, y_end):
            # Graphic box border shows a continuous horizontal luminance step across >= 45% of width
            diff = np.abs(g[y, :] - g[max(0, y - 3), :])
            cov = float(np.mean(diff >= 10.0))
            if cov >= 0.45 and cov > best_cov:
                best_cov = cov
                best_y = y
        if best_y is not None:
            hit_rows.append(best_y)

    if len(hit_rows) < max(3, int(len(frames) * 0.75)):
        return {"detected": False, "banner_top_pct": 1.0}
    if max(hit_rows) - min(hit_rows) > 5:
        return {"detected": False, "banner_top_pct": 1.0}
    med_y = int(np.median(hit_rows))
    return {
        "detected": True,
        "banner_top_pct": round(med_y / max(1, h), 3),
    }


def analyze_reference_video(
    video_path: Path,
    *,
    hardware_profile: str = "auto",
    max_analysis_sec: float = 90.0,
    include_timeline_inputs: bool = False,
) -> dict[str, Any]:
    """Extract objective temporal, color, framing, and audio Style DNA from a local video."""
    resolved = Path(video_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Reference video not found: {video_path}")

    caps = detect_hardware(hardware_profile)
    probe_proc = subprocess.run(
        [
            caps.ffprobe_path,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(resolved),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if probe_proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {probe_proc.stderr.strip()}")
    pdata = json.loads(probe_proc.stdout or "{}")
    v_stream = next((s for s in pdata.get("streams", []) if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in pdata.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise ValueError("Reference file has no video stream.")

    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    fps = float(Fraction(v_stream.get("avg_frame_rate") or "30/1"))
    dur = float(v_stream.get("duration") or pdata.get("format", {}).get("duration") or 0.0)
    window_dur = min(max(1.0, dur), max_analysis_sec)

    # 1. Downscaled FFmpeg scene cut telemetry (fast on 8 GB M1 even for 4K sources)
    cut_cmd = [
        caps.ffmpeg_path,
        "-hide_banner",
        "-v",
        "info",
        "-t",
        f"{window_dur:.2f}",
        "-i",
        str(resolved),
        "-vf",
        "scale=320:-2,select='gt(scene,0.23)',showinfo",
        "-f",
        "null",
        "-",
    ]
    cut_proc = subprocess.run(cut_cmd, capture_output=True, text=True, timeout=60)
    if cut_proc.returncode:
        raise ValueError("Could not decode reference for shot analysis.")
    raw_cuts = [round(float(m), 3) for m in re.findall(r"pts_time:([0-9.]+)", cut_proc.stderr)]
    cuts = [c for c in raw_cuts if 0.15 < c < window_dur - 0.15]
    boundaries = [0.0, *cuts, round(window_dur, 3)]
    shot_durations = [round(boundaries[i + 1] - boundaries[i], 2) for i in range(len(boundaries) - 1)]
    opening_shots = [boundaries[i + 1] - boundaries[i] for i in range(len(boundaries) - 1) if boundaries[i] < 15.0]
    median_shot = round(float(np.median(shot_durations)), 2) if shot_durations else round(window_dur, 2)
    mean_shot = round(float(np.mean(shot_durations)), 2) if shot_durations else round(window_dur, 2)
    opening_median = round(float(np.median(opening_shots)), 2) if opening_shots else median_shot
    cuts_per_min = round(len(cuts) / max(0.05, window_dur / 60.0), 1)

    # 2. Color, luminance, contrast, and lower-third banner / framing inspection
    cap = cv2.VideoCapture(str(resolved))
    haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    lumas, sats, warmths, contrasts = [], [], [], []
    face_counts: list[int] = []
    face_boxes_y: list[tuple[float, float]] = []
    timeline_frames = []
    sample_ts = [round(window_dur * (i + 0.5) / 8.0, 2) for i in range(8)]
    try:
        for ts in sample_ts:
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ok, img = cap.read()
            if not ok or img is None:
                continue
            small = cv2.resize(img, (270, max(160, int(270 * img.shape[0] / max(1, img.shape[1])))))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            v_ch = hsv[:, :, 2].astype(np.float32)
            lumas.append(float(np.mean(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY))))
            contrasts.append(float(np.percentile(v_ch, 90) - np.percentile(v_ch, 10)))
            sats.append(float(np.mean(hsv[:, :, 1])))
            warmths.append(float(np.mean(small[:, :, 2].astype(np.float32) - small[:, :, 0].astype(np.float32))))
            if not haar.empty():
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                faces = haar.detectMultiScale(gray, 1.12, 4, minSize=(18, 18))
                face_counts.append(len(faces))
                sh = small.shape[0]
                for (_, fy, _, fbh) in faces:
                    face_boxes_y.append((round(fy / sh, 3), round((fy + fbh) / sh, 3)))
            if include_timeline_inputs:
                sh, sw = small.shape[:2]
                timeline_frames.append({
                    "requested_sec": ts,
                    "face_boxes_xywh": None if haar.empty() else [
                        [round(x / sw, 3), round(y / sh, 3), round(fw / sw, 3), round(fh / sh, 3)]
                        for x, y, fw, fh in faces
                    ],
                    "luma_255": round(lumas[-1], 1),
                    "saturation_255": round(sats[-1], 1),
                    "warmth_r_minus_b": round(warmths[-1], 1),
                    "tonal_contrast": round(contrasts[-1], 1),
                })
    finally:
        cap.release()

    banner_info = detect_persistent_lower_banner(resolved, sample_ts[:5])
    if not lumas:
        raise ValueError("No reference frames could be sampled.")
    mean_luma = round(float(np.mean(lumas)), 1) if lumas else 120.0
    mean_sat = round(float(np.mean(sats)), 1) if sats else 100.0
    mean_warmth = round(float(np.mean(warmths)), 1) if warmths else 0.0
    mean_contrast = round(float(np.mean(contrasts)), 1) if contrasts else 110.0
    mean_faces = round(float(np.mean(face_counts)), 2) if face_counts else 0.0

    # 3. Audio loudness / dynamic crest measurement
    audio_rms_db = None
    audio_crest_db = None
    pause_ratio = 0.0
    block_dbfs_percentiles = None
    if a_stream is not None:
        aud = subprocess.run(
            [
                caps.ffmpeg_path, "-nostdin", "-v", "error", "-t", f"{window_dur:.2f}",
                "-i", str(resolved), "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
            ],
            capture_output=True,
            timeout=20,
        )
        if aud.returncode == 0 and aud.stdout:
            from clipflow.core.native import get_native

            native = get_native()
            rust_audio = native.audio_dynamics_pcm16(aud.stdout, 8000) if native is not None else None
            if rust_audio is not None:
                audio_rms_db = rust_audio["rms_dbfs"]
                audio_crest_db = rust_audio["crest_db"]
                pause_ratio = rust_audio["pause_ratio"]
                if include_timeline_inputs:
                    block_dbfs_percentiles = rust_audio["block_dbfs_p10_p50_p90"]
            else:
                pcm = np.frombuffer(aud.stdout, dtype=np.int16).astype(np.float32) / 32768.0
                if len(pcm) >= 800:
                    rms = float(np.sqrt(np.mean(pcm * pcm)))
                    peak = float(np.max(np.abs(pcm)))
                    audio_rms_db = round(float(20.0 * np.log10(rms + 1e-6)), 1)
                    audio_crest_db = round(float(20.0 * np.log10((peak + 1e-6) / (rms + 1e-6))), 1)
                    win_n = 1600  # 200ms blocks
                    blocks = pcm[: (len(pcm) // win_n) * win_n].reshape(-1, win_n)
                    block_rms = np.sqrt(np.mean(blocks * blocks, axis=1))
                    if len(block_rms):
                        pause_ratio = round(float(np.mean(block_rms < (rms * 0.22))), 2)
                        if include_timeline_inputs:
                            levels = 20 * np.log10(np.maximum(block_rms, 1e-6))
                            block_dbfs_percentiles = [round(float(v), 1) for v in np.percentile(levels, [10, 50, 90])]

    # 4. Convert measured telemetry -> honest inferred editorial Style DNA & ClipFlow preset patch
    is_fast_hook_editorial = opening_median <= 3.0 and cuts_per_min >= 8.0
    is_warm_cinematic = mean_warmth >= 12.0 and mean_luma < 125.0
    is_talking_head = mean_faces >= 0.7

    if is_fast_hook_editorial and not is_talking_head:
        rec_style = "cinematic_editorial" if is_warm_cinematic else "kinetic_typography"
        pacing_label = "fast_opening_then_explanatory_hold" if median_shot < max(shot_durations or [0]) * 0.45 else "fast_rhythmic"
    elif is_talking_head and cuts_per_min < 6.0:
        rec_style = "modern_podcast"
        pacing_label = "conversational_podcast"
    elif is_warm_cinematic:
        rec_style = "vintage_film" if mean_sat < 95.0 else "cinematic_editorial"
        pacing_label = "deliberate_cinematic"
    else:
        rec_style = "modern_podcast"
        pacing_label = "balanced_editorial"

    observations = inspect_bursts(resolved, window_dur, include_timeline_inputs=include_timeline_inputs)
    count = observations["approximate_words"]
    caption_mode = ("single_word" if count<=1.5 else "phrase") if count is not None else "unknown"
    color_preset = "kodak_warm" if mean_warmth >= 18.0 else ("moody_doc" if mean_luma < 85.0 else "clean_commercial")
    eff_cfg = EffectsConfig(color_grade_preset=color_preset)
    snd_cfg = SoundDesignConfig()

    # Choose clear caption y-anchor avoiding face bottom and persistent banner top
    max_face_bot = max((b[1] for b in face_boxes_y), default=0.58)
    safe_y = 0.72
    if banner_info["detected"]:
        safe_y = min(0.72, max(0.58, banner_info["banner_top_pct"] - 0.11))
    elif max_face_bot > 0.62:
        safe_y = min(0.80, max_face_bot + 0.08)

    if observations["caption_center_y"] is not None:
        safe_y = observations["caption_center_y"]
    clipflow_patch = {
        "subtitle_enabled": count is not None or not observations["ocr_frames"],
        "subtitle_style": rec_style,
        "caption_mode": caption_mode,
        "font_family": "Montserrat" if rec_style in {"modern_podcast", "kinetic_typography"} else "Inter",
        "secondary_font_family": "Cormorant Garamond" if is_warm_cinematic else "Playfair Display",
        "font_weight": 700 if caption_mode == "single_word" else 600,
        "subtitle_font_size": (max(24, min(120, round(observations["caption_height"] * 1920 / .75)))
                               if observations["caption_height"] else 56),
        "subtitle_position_y_pct": round(safe_y, 2),
        "crop_mode": "auto_podcast_director" if is_talking_head else "auto_layout",
        "effects": eff_cfg.to_dict(),
        "sound_design": snd_cfg.to_dict(),
    }

    return {
        **({"timeline_inputs": {
            "boundaries_sec": boundaries,
            "frame_samples": timeline_frames,
            "audio_block_dbfs_p10_p50_p90": block_dbfs_percentiles,
        }} if include_timeline_inputs else {}),
        "source_name": resolved.name,
        "measured": {
            "width": width,
            "height": height,
            "aspect_ratio": str(Fraction(width,height)).replace("/",":"),
            "fps": round(fps, 3),
            "analyzed_duration_sec": round(window_dur, 2),
            "full_duration_sec": round(dur, 2),
            "shot_count_in_window": len(shot_durations),
            "shot_durations_sec": shot_durations,
            "opening_median_shot_sec": opening_median,
            "median_shot_sec": median_shot,
            "mean_shot_sec": mean_shot,
            "cuts_per_min": cuts_per_min,
            "mean_luma_255": mean_luma,
            "mean_saturation_255": mean_sat,
            "mean_warmth_r_minus_b": mean_warmth,
            "mean_tonal_contrast": mean_contrast,
            "mean_detected_faces_per_frame": mean_faces,
            "persistent_lower_banner": banner_info,
            "audio_rms_db": audio_rms_db,
            "audio_crest_db": audio_crest_db,
            "pause_ratio": pause_ratio,
        },
        "estimated": observations,
        "style_dna": {
            "caption_appearance": observations["caption_evidence"],
            "caption_timing_mode": caption_mode,
            "typography_characteristics": f"{clipflow_patch['font_family']} + {clipflow_patch['secondary_font_family']} (inferred tone pairing)",
            "animation_curves": "unknown",
            "shot_duration_distribution": pacing_label,
            "zoom_behavior": "see sampled affine scale ratios; subject movement can mimic zoom",
            "framing_strategy": clipflow_patch["crop_mode"],
            "color_characteristics": {
                "preset_mapped": color_preset,
                "warmth": "warm" if mean_warmth >= 12.0 else ("cool" if mean_warmth <= -8.0 else "neutral"),
                "key_exposure": "low_key_moody" if mean_luma < 90.0 else "balanced_bright",
            },
            "transition_characteristics": "cut times measured; motivation unknown",
            "sound_design_characteristics": "source RMS and crest measured; sound effects and mastering target unknown",
            "effects_intensity": {
                "grain": eff_cfg.film_grain_intensity,
                "vignette": eff_cfg.vignette_intensity,
                "film_burn": eff_cfg.film_burn_intensity,
            },
            "motion_graphics_characteristics": "minimal graphic overlays preserving negative space" if is_fast_hook_editorial else "caption-first dialogue clarity",
        },
        "unknown_or_unrecoverable": [
            "speech_to_visual_sync, transition_duration, film_burn_identity and text_animation_curve",
            "exact_licensed_font_family_identity (pixel inspection cannot guarantee exact typeface licensing)",
            "proprietary_nle_plugins_or_presets (e.g. specific Premiere/After Effects scripts)",
            "exact_3d_lut_lookup_table (only aggregate luminance, contrast, saturation & warmth bias are measurable)",
        ],
        "recommended_clipflow_settings": clipflow_patch,
    }
