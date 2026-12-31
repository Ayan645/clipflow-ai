"""Automated visual, typography, A/V sync, face-safe, and editorial quality control."""

from __future__ import annotations

from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
from typing import Any

import cv2
import numpy as np
from sqlalchemy import select

from clipflow.config import Settings
from clipflow.core.hardware import detect_hardware
from clipflow.core.typography import group_semantic_phrases
from clipflow.services.editor import get_platform_safe_zone
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, Clip, EditingTemplate, SourceMedia, TranscriptSegment


class ClipsQCService:
    """Runs factual, objective inspection against rendered video files and clip timelines."""

    def __init__(self, db: DatabaseManager, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def inspect_clip(self, clip_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            if not src:
                raise KeyError(f"Source {clip.source_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            tpl = session.get(EditingTemplate, clip.template_id) if clip.template_id else None
            segments = list(
                session.scalars(
                    select(TranscriptSegment)
                    .where(
                        TranscriptSegment.source_id == src.id,
                        TranscriptSegment.end_sec >= clip.trim_start_sec,
                        TranscriptSegment.start_sec <= clip.trim_end_sec,
                    )
                    .order_by(TranscriptSegment.segment_index)
                ).all()
            )

            out_path = Path(clip.output_video_path) if clip.output_video_path else None
            trim_s = float(clip.trim_start_sec)
            trim_e = float(clip.trim_end_sec)
            hook_text = (getattr(clip, "hook_text", None) or "").strip()
            hook_style = str(getattr(clip, "hook_style", "animated_headline") or "animated_headline")
            platform_target = str(getattr(clip, "platform_target", "universal_vertical") or "universal_vertical")
            crop_mode = str(getattr(clip, "crop_mode", "") or "")
            style_ov = json.loads(getattr(clip, "style_overrides_json", "") or "{}")
            caps_ov = json.loads(clip.captions_override_json) if clip.captions_override_json else None
            source_words = [w for seg in segments for w in json.loads(seg.words_json or "[]")]
            camp_aspect = campaign.aspect_ratio if campaign else "9:16"

            tpl_effects = {}
            if tpl and getattr(tpl, "effects_json", None):
                try:
                    tpl_effects = json.loads(tpl.effects_json or "{}")
                except Exception:
                    tpl_effects = {}
            eff_cfg = {**tpl_effects, **(style_ov.get("effects") or {})}
            wide_framing_mode = str(style_ov.get("wide_framing_mode") or "auto")
            has_explicit_sub_y = "subtitle_position_y_pct" in style_ov and style_ov.get("subtitle_position_y_pct") is not None
            if has_explicit_sub_y:
                sub_y_pct = float(style_ov["subtitle_position_y_pct"])
            elif wide_framing_mode == "editorial_stage":
                sub_y_pct = 0.740
            else:
                sub_y_pct = float(tpl.subtitle_position_y_pct if tpl else 0.74)
            sub_style = str(style_ov.get("subtitle_style") or (tpl.subtitle_style if tpl else "modern_podcast"))
            caption_mode = str(style_ov.get("caption_mode") or "auto").lower()
            sub_enabled = bool(tpl.subtitle_enabled) if tpl else True

        single_word_styles = {
            "studio_podcast",
            "modern_podcast",
            "cinematic_editorial",
            "emotional_storytelling",
            "luxury_editorial",
            "documentary",
            "minimalist",
            "kinetic_typography",
            "streamer_reaction",
            "gaming",
        }
        is_single_word = sub_style in single_word_styles or caption_mode == "single_word"
        glyph_half_h = 64.0 if is_single_word else 75.0

        issues: list[dict[str, Any]] = []
        metrics: dict[str, Any] = {
            "clip_id": clip_id,
            "platform_target": platform_target,
            "subtitle_style": sub_style,
            "wide_framing_mode": wide_framing_mode,
            "resolved_caption_y_pct": round(sub_y_pct, 3),
        }

        def _add(severity: str, code: str, message: str, time_sec: float | None = None) -> None:
            issues.append(
                {
                    "severity": severity,
                    "code": code,
                    "message": message,
                    "time_sec": round(time_sec, 3) if time_sec is not None else None,
                }
            )

        # 1. Word-boundary trim check (catches abrupt mid-word slicing)
        for boundary_name, t_bound in (("trim_start", trim_s), ("trim_end", trim_e)):
            for w in source_words:
                ws = float(w.get("start", 0.0))
                we = float(w.get("end", 0.0))
                if we - ws >= 0.14 and (ws + 0.06) < t_bound < (we - 0.06):
                    _add(
                        "warning",
                        f"abrupt_{boundary_name}",
                        f"{boundary_name} ({t_bound:.2f}s) cuts through word '{w.get('word', '')}' ({ws:.2f}s-{we:.2f}s).",
                        time_sec=t_bound,
                    )
                    break

        # 2. Safe zone check for configured caption placement
        sz = get_platform_safe_zone(platform_target)
        sub_y_px = sub_y_pct * 1920.0
        if sub_y_px + glyph_half_h > 1920.0 - sz.bottom_px:
            _add(
                "warning",
                "caption_safe_zone_bottom",
                f"Subtitle placement ({sub_y_pct:.0%}) sits inside the {platform_target} bottom UI safe zone.",
            )
        elif sub_y_px - glyph_half_h < sz.top_px:
            _add(
                "warning",
                "caption_safe_zone_top",
                f"Subtitle placement ({sub_y_pct:.0%}) overlaps the {platform_target} top HUD safe zone.",
            )

        # 3. Hook & effects intensity sanity check
        if hook_style != "none" and not hook_text:
            _add(
                "warning",
                "missing_opening_hook",
                "No opening hook text set; adding a 2-3s opening hook usually improves 3-second hold rate.",
            )
        if float(eff_cfg.get("film_burn_intensity", 0.0) or 0.0) > 0.7:
            _add("warning", "excessive_film_burn", "Film burn intensity > 0.70 may obscure speaker clarity.")
        if float(eff_cfg.get("film_grain_intensity", 0.0) or 0.0) > 0.45:
            _add("warning", "excessive_film_grain", "Film grain intensity > 0.45 may trigger heavy codec macroblocking.")

        # 4. Caption line/glyph sanity on word overrides
        active_words = caps_ov if caps_ov is not None else [
            w for w in source_words if trim_s <= float(w.get("end", 0.0)) and float(w.get("start", 0.0)) <= trim_e
        ]
        if sub_enabled and active_words:
            zero_dur_words = [
                w for w in active_words
                if float(w.get("end", 0.0)) <= float(w.get("start", 0.0))
            ]
            metrics["zero_duration_word_count"] = len(zero_dur_words)
            if zero_dur_words:
                _add(
                    "warning",
                    "zero_duration_words",
                    f"{len(zero_dur_words)} transcript word(s) have 0ms duration (start >= end) before timing repair.",
                    time_sec=float(zero_dur_words[0].get("start", 0.0)),
                )
            groups = group_semantic_phrases(active_words, style=sub_style, max_words=5)
            long_groups = [g for g in groups if len(" ".join(w["word"] for w in g["words"])) > 54]
            if long_groups:
                _add(
                    "warning",
                    "caption_long_phrase",
                    f"{len(long_groups)} caption group(s) exceed 54 characters and may wrap awkwardly.",
                    time_sec=float(long_groups[0]["start"]),
                )

        # 5. Rendered file verification via ffprobe + OpenCV frame & Haar face inspection
        if out_path is None or not out_path.exists():
            _add("error", "not_rendered", "Rendered output MP4 does not exist yet. Render draft or final before QC.")
            return {
                "clip_id": clip_id,
                "status": "fail",
                "summary": "Output video not rendered yet.",
                "issues": issues,
                "metrics": metrics,
            }

        caps = detect_hardware(self.settings.hardware_profile)
        probe_proc = subprocess.run(
            [
                caps.ffprobe_path,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if probe_proc.returncode != 0:
            _add("error", "corrupt_output", f"ffprobe failed to read rendered file: {probe_proc.stderr.strip()}")
            return {
                "clip_id": clip_id,
                "status": "fail",
                "summary": "Rendered file cannot be probed.",
                "issues": issues,
                "metrics": metrics,
            }

        probe_data = json.loads(probe_proc.stdout or "{}")
        streams = probe_data.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not v_stream:
            _add("error", "missing_video_stream", "Rendered output has no video stream.")
        else:
            w = int(v_stream.get("width") or 0)
            h = int(v_stream.get("height") or 0)
            fps = float(Fraction(v_stream.get("avg_frame_rate") or "30/1"))
            v_dur = float(v_stream.get("duration") or probe_data.get("format", {}).get("duration") or 0.0)
            metrics.update({"width": w, "height": h, "fps": round(fps, 2), "duration_sec": round(v_dur, 3)})
            if camp_aspect == "9:16" and (w >= h or h < 900):
                _add("error", "wrong_aspect_ratio", f"Rendered geometry {w}x{h} is not vertical 9:16.")

        if src.has_audio and not a_stream:
            _add("error", "missing_audio_stream", "Source has audio, but rendered MP4 contains no audio track.")
        elif v_stream and a_stream:
            v0 = float(v_stream.get("start_time") or 0.0)
            a0 = float(a_stream.get("start_time") or 0.0)
            v_dur = float(v_stream.get("duration") or 0.0)
            a_dur = float(a_stream.get("duration") or 0.0)
            skew = max(abs(v0 - a0), abs((v0 + v_dur) - (a0 + a_dur)))
            metrics["av_endpoint_skew_sec"] = round(skew, 4)
            if skew > 0.12:
                _add("warning", "av_endpoint_skew", f"Video/audio endpoints differ by {skew:.3f}s (check sync).")

            # Quick RMS/peak sanity on rendered audio track
            aud_proc = subprocess.run(
                [
                    caps.ffmpeg_path,
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    str(out_path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "8000",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=15,
            )
            if aud_proc.returncode == 0 and aud_proc.stdout:
                samples = np.frombuffer(aud_proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
                if len(samples):
                    rms = float(np.sqrt(np.mean(samples * samples)))
                    peak = float(np.max(np.abs(samples)))
                    metrics["audio_rms"] = round(rms, 4)
                    metrics["audio_peak"] = round(peak, 4)
                    if rms < 0.002 and source_words:
                        _add("warning", "silent_audio", "Rendered clip audio appears near-silent despite transcript words.")
                    if peak >= 0.995:
                        _add("warning", "audio_clipping", "Rendered audio hits 0 dBFS peak; possible digital clipping.")

        # Visual frame checks (contrast in subtitle band, face obstruction, black-frame check)
        cap = cv2.VideoCapture(str(out_path))
        haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        qc_landmarker = None
        lm_task = self.settings.models_dir / "face_landmarker.task"
        if type(haar).__module__.startswith("cv2") and lm_task.is_file():
            try:
                import mediapipe as mp
                from mediapipe.tasks import python as mp_tasks
                from mediapipe.tasks.python import vision

                qc_landmarker = vision.FaceLandmarker.create_from_options(
                    vision.FaceLandmarkerOptions(
                        base_options=mp_tasks.BaseOptions(model_asset_path=str(lm_task)),
                        running_mode=vision.RunningMode.IMAGE,
                        num_faces=4,
                        min_face_detection_confidence=0.35,
                        min_face_presence_confidence=0.35,
                    )
                )
            except Exception:
                qc_landmarker = None
        contrasts: list[float] = []
        face_overlaps: list[float] = []
        try:
            dur = float(metrics.get("duration_sec") or 0.0)
            sample_times = [round(dur * f, 2) for f in (0.15, 0.42, 0.68, 0.85)] if dur > 0.4 else [0.2]
            prev_frame_small = None
            motion_deltas: list[float] = []
            for ts in sample_times:
                cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                fh, fw = frame.shape[:2]
                small = cv2.resize(frame, (min(480, fw), max(2, int(fh * min(480, fw) / max(1, fw)))))
                if float(np.std(small)) < 4.5:
                    _add("warning", "flat_frame", f"Sampled frame at {ts:.2f}s looks nearly uniform/blank.", time_sec=ts)
                if prev_frame_small is not None and prev_frame_small.shape == small.shape:
                    motion_deltas.append(float(np.mean(cv2.absdiff(prev_frame_small, small))))
                prev_frame_small = small

                # Caption ROI contrast check
                allows_stacked_layout = crop_mode in {"auto_podcast_director", "split_screen"}
                cand_ys = [sub_y_pct]
                if allows_stacked_layout and wide_framing_mode in {"dual_stack", "auto"}:
                    cand_ys.append(0.48)
                best_frame_contrast: float | None = None
                for y_cand in cand_ys:
                    cy0 = max(0, int((y_cand - 0.07) * fh))
                    cy1 = min(fh, int((y_cand + 0.07) * fh))
                    cx0 = int(fw * 0.12)
                    cx1 = int(fw * 0.88)
                    roi = frame[cy0:cy1, cx0:cx1]
                    if roi.size:
                        rgb = roi[:, :, ::-1].astype(np.float32) / 255.0
                        lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
                        lo, hi = np.percentile(lum, [10, 99.5 if is_single_word else 95])
                        c_val = float((hi + 0.05) / (lo + 0.05))
                        if best_frame_contrast is None or c_val > best_frame_contrast:
                            best_frame_contrast = c_val
                if best_frame_contrast is not None:
                    # In single-word mode, skip silent-pause frames over solid dark margins when checking contrast
                    if not (is_single_word and active_words and not any(float(w.get("start", 0.0)) <= ts <= float(w.get("end", 0.0)) for w in active_words)):
                        contrasts.append(best_frame_contrast)

                # Face obstruction check vs effective subtitle vertical band
                norm_faces: list[tuple[float, float]] = []
                if qc_landmarker is not None:
                    import mediapipe as mp
                    mp_res = qc_landmarker.detect(
                        mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
                    )
                    for lms in (mp_res.face_landmarks or []):
                        ys = [float(p.y) for p in lms]
                        if ys and (max(ys) - min(ys)) >= 0.08:
                            norm_faces.append((max(0.0, min(ys)), min(1.0, max(ys))))
                elif not haar.empty():
                    sh_s, sw_s = small.shape[:2]
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    faces = haar.detectMultiScale(gray, 1.12, 5, minSize=(24, 24))
                    norm_faces = [
                        (fy / max(1, sh_s), (fy + fbh) / max(1, sh_s))
                        for (_, fy, fbw, fbh) in faces
                        if (fbh / max(1, sh_s)) >= 0.115
                        and (fbw / max(1, sw_s)) >= 0.12
                        and 0.55 <= (fbw / max(1.0, fbh)) <= 1.75
                    ]
                if norm_faces or not haar.empty():
                    has_upper = any((top_n + bot_n) * 0.5 < 0.44 for top_n, bot_n in norm_faces)
                    has_lower = any((top_n + bot_n) * 0.5 > 0.54 for top_n, bot_n in norm_faces)
                    # Detect actual rendered dual-stack horizontal divider seam near 50% height on full-res frame (outer edges clear of centered captions)
                    has_split_seam = False
                    if allows_stacked_layout and wide_framing_mode in {"dual_stack", "auto"}:
                        seam_y0 = max(0, int(fh * 0.485))
                        seam_y1 = min(fh, int(fh * 0.515))
                        edge_w = max(4, fw // 8)
                        if seam_y1 > seam_y0 and fw > edge_w * 2:
                            seam_edges = np.concatenate(
                                [frame[seam_y0:seam_y1, :edge_w], frame[seam_y0:seam_y1, fw - edge_w :]],
                                axis=1,
                            )
                            row_means = seam_edges.mean(axis=(1, 2))
                            row_stds = seam_edges.std(axis=(1, 2))
                            has_split_seam = bool(np.any((row_means <= 48.0) & (row_stds <= 20.0)))
                    is_stacked_frame = (
                        (
                            (len(norm_faces) >= 2 and has_upper and has_lower)
                            or (len(norm_faces) >= 1 and has_split_seam)
                        )
                        and allows_stacked_layout
                        and wide_framing_mode in {"dual_stack", "auto"}
                    )
                    eff_sub_y = 0.48 if is_stacked_frame else sub_y_pct
                    for top_n, bot_n in norm_faces:
                        inter_h = max(0.0, min(bot_n, eff_sub_y + 0.065) - max(top_n, eff_sub_y - 0.065))
                        ratio = inter_h / max(0.01, bot_n - top_n)
                        face_overlaps.append(ratio)
                        if ratio > 0.35:
                            _add(
                                "warning",
                                "face_caption_overlap",
                                f"Subtitle band may overlap detected face ({ratio:.0%}) at {ts:.2f}s.",
                                time_sec=ts,
                            )
            if contrasts:
                min_contrast = min(contrasts)
                metrics["min_caption_region_contrast"] = round(min_contrast, 2)
                if min_contrast < 2.2:
                    _add(
                        "warning",
                        "low_caption_contrast",
                        f"Caption zone contrast ratio is low ({min_contrast:.2f}x); consider stronger shadow or auto-contrast.",
                    )
            if motion_deltas:
                metrics["mean_frame_motion"] = round(float(np.mean(motion_deltas)), 3)
        finally:
            cap.release()
            if qc_landmarker is not None:
                qc_landmarker.close()

        has_error = any(i["severity"] == "error" for i in issues)
        has_warn = any(i["severity"] == "warning" for i in issues)
        status = "fail" if has_error else ("warnings" if has_warn else "pass")
        summary = (
            f"QC failed with {sum(1 for i in issues if i['severity'] == 'error')} error(s)."
            if has_error
            else (
                f"QC passed technical checks with {len(issues)} advisory warning(s)."
                if has_warn
                else "All automated visual, audio sync, safe-zone, and trim boundary checks passed."
            )
        )
        return {
            "clip_id": clip_id,
            "status": status,
            "summary": summary,
            "issues": issues,
            "metrics": metrics,
        }
