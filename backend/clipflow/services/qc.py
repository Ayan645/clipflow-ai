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
from clipflow.core.native import get_native
from clipflow.core.sequence_review import (
    FoleyReference, ProtectedHold, REVIEW_SAMPLE_RATE, inspect_foley, inspect_mono, inspect_motion,
)
from clipflow.core.timeline_view import render_cut_boundary_sheet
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

            # Quick RMS/peak sanity + Rust ITU-R BS.1770 LUFS / true-peak check on rendered audio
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
                    "2",
                    "-ar",
                    "48000",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=15,
            )
            if aud_proc.returncode == 0 and aud_proc.stdout:
                pcm_stereo = np.frombuffer(aud_proc.stdout, dtype=np.int16)
                samples = pcm_stereo.astype(np.float32) / 32768.0
                if len(samples):
                    rms = float(np.sqrt(np.mean(samples * samples)))
                    peak = float(np.max(np.abs(samples)))
                    metrics["audio_rms"] = round(rms, 4)
                    metrics["audio_peak"] = round(peak, 4)
                    if rms < 0.002 and source_words:
                        _add("warning", "silent_audio", "Rendered clip audio appears near-silent despite transcript words.")
                    if peak >= 0.995:
                        _add("warning", "audio_clipping", "Rendered audio hits 0 dBFS peak; possible digital clipping.")
                native = get_native()
                if native is not None and len(aud_proc.stdout) >= 48000:
                    try:
                        loud = native.analyze_loudness_pcm16(aud_proc.stdout, 2, 48000)
                        if loud:
                            metrics["integrated_lufs"] = loud["integrated_lufs"]
                            metrics["true_peak_dbtp"] = loud["true_peak_dbtp"]
                            metrics["dynamic_range_db"] = loud["dynamic_range_db"]
                            metrics["clipped_samples"] = loud["clipped_samples"]
                            if loud["clipped_samples"] > 0:
                                _add(
                                    "warning",
                                    "audio_clipped_samples",
                                    f"Rendered audio has {loud['clipped_samples']} clipped sample(s) (true peak {loud['true_peak_dbtp']:.1f} dBTP).",
                                )
                            elif loud["true_peak_dbtp"] > -0.5:
                                _add(
                                    "warning",
                                    "high_true_peak",
                                    f"True peak ({loud['true_peak_dbtp']:.1f} dBTP) exceeds -0.5 dBTP headroom target.",
                                )
                    except Exception:
                        pass

        # Visual frame checks (contrast in subtitle band, face obstruction, black-frame check)
        cap = cv2.VideoCapture(str(out_path))
        haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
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
                cand_ys = [sub_y_pct]
                if wide_framing_mode == "dual_stack" or crop_mode in {"auto_podcast_director", "split_screen"}:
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
                if not haar.empty():
                    sh_s, sw_s = small.shape[:2]
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    faces = haar.detectMultiScale(gray, 1.12, 4, minSize=(24, 24))
                    norm_faces = [(fy / max(1, sh_s), (fy + fbh) / max(1, sh_s)) for (_, fy, _, fbh) in faces]
                    has_upper = any((top_n + bot_n) * 0.5 < 0.44 for top_n, bot_n in norm_faces)
                    has_lower = any((top_n + bot_n) * 0.5 > 0.54 for top_n, bot_n in norm_faces)
                    is_stacked_frame = (
                        len(norm_faces) >= 2
                        and has_upper
                        and has_lower
                        and (wide_framing_mode == "dual_stack" or (wide_framing_mode == "auto" and crop_mode in {"auto_podcast_director", "split_screen"}))
                    )
                    eff_sub_y = 0.48 if is_stacked_frame else sub_y_pct
                    native_sz = get_native()
                    if native_sz is not None and faces:
                        plat_key = platform_target if platform_target in {"instagram_reels", "youtube_shorts", "tiktok"} else "instagram_reels"
                        cap_box = [0.12, max(0.0, eff_sub_y - 0.065), 0.88, min(1.0, eff_sub_y + 0.065)]
                        face_boxes = [
                            [fx / max(1, sw_s), fy / max(1, sh_s), (fx + fbw) / max(1, sw_s), (fy + fbh) / max(1, sh_s)]
                            for (fx, fy, fbw, fbh) in faces
                        ]
                        try:
                            sz_rep = native_sz.validate_caption_safe_zone(plat_key, cap_box, face_boxes, [])
                            metrics.setdefault("rust_safe_zone_checks", []).append({"time_sec": ts, "passed": sz_rep["passed"], "issue_count": len(sz_rep["issues"])})
                        except Exception:
                            pass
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

        seq_eval = self.inspect_rendered_sequence(
            out_path,
            cut_times=[],
            source_words=active_words,
            beat_times=None,
            is_cinema=(sub_enabled is False),
        )
        for item in seq_eval["issues"]:
            if not any(existing["code"] == item["code"] and existing.get("time_sec") == item.get("time_sec") for existing in issues):
                issues.append(item)
        metrics["editorial_evaluation"] = seq_eval["metrics"]
        if seq_eval["remediation_suggestions"]:
            metrics["remediation_suggestions"] = seq_eval["remediation_suggestions"]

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

    def inspect_rendered_sequence(
        self,
        video_path: Path,
        *,
        cut_times: list[float] | None = None,
        source_words: list[dict[str, Any]] | None = None,
        beat_times: list[float] | None = None,
        is_cinema: bool = False,
        diagnostic_png: Path | None = None,
        playback_review: bool = False,
        protected_holds: tuple[ProtectedHold, ...] = (),
        foley_reference: FoleyReference | None = None,
    ) -> dict[str, Any]:
        """Self-evaluate rendered output around opening, cut boundaries, pacing, music sync, and ending."""
        video_path = Path(video_path)
        caps = detect_hardware(self.settings.hardware_profile)
        issues: list[dict[str, Any]] = []
        suggestions: list[dict[str, Any]] = []
        metrics: dict[str, Any] = {}

        def _rec(sev: str, code: str, msg: str, t_sec: float | None = None, action: dict[str, Any] | None = None) -> None:
            issues.append({
                "severity": sev,
                "code": code,
                "message": msg,
                "time_sec": round(t_sec, 3) if t_sec is not None else None,
            })
            if action:
                suggestions.append({**action, "code": code, "time_sec": round(t_sec, 3) if t_sec is not None else None})

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            _rec("error", "unreadable_render", f"Could not open rendered video: {video_path.name}")
            return {"status": "fail", "issues": issues, "metrics": metrics, "remediation_suggestions": suggestions}

        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
            n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            dur = n_frames / max(1.0, fps)
            metrics["rendered_duration_sec"] = round(dur, 3)
            cuts = sorted({round(float(t), 3) for t in (cut_times or []) if 0.05 < float(t) < dur - 0.05})

            def _read_small(ts: float) -> np.ndarray | None:
                cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, min(dur - 0.02, ts)) * 1000.0)
                ok, frm = cap.read()
                if not ok or frm is None:
                    return None
                return cv2.resize(frm, (240, max(2, int(round(frm.shape[0] * 240 / max(1, frm.shape[1]))))))

            # 1. Opening hook & visual impact (0..2.0s)
            open_frames = [f for f in (_read_small(t) for t in (0.12, 0.55, 1.05, 1.55, 1.95) if t < dur) if f is not None]
            if len(open_frames) >= 2:
                open_stds = [float(np.std(f)) for f in open_frames]
                open_motion = float(np.mean([float(np.mean(cv2.absdiff(a, b))) for a, b in zip(open_frames, open_frames[1:])]))
                metrics["opening_luma_std"] = round(min(open_stds), 2)
                metrics["opening_motion"] = round(open_motion, 2)
                if max(open_stds) < 6.0:
                    _rec("warning", "flat_opening", "Opening 2s holds a nearly blank/uniform image.", 0.5, {"action": "trim_opening_lead"})

            # 2. Rendered cut-boundary continuity (flash / duplicate jump / micro-shot / mid-word slice)
            dup_cuts: list[float] = []
            flash_cuts: list[float] = []
            for ct in cuts:
                f_pre = _read_small(ct - 0.06)
                f_post = _read_small(ct + 0.06)
                for lbl_t, f_edge in ((ct - 0.04, f_pre), (ct + 0.04, f_post)):
                    if f_edge is not None and ct < dur - 2.0 and (float(np.mean(f_edge)) < 9.0 or float(np.std(f_edge)) < 4.5):
                        flash_cuts.append(ct)
                        _rec("warning", "cut_black_flash", f"Near-blank/black flash frame adjacent to cut at {ct:.2f}s.", ct, {"action": "adjust_cut_offset", "offset_sec": 0.08})
                        break
                if f_pre is not None and f_post is not None:
                    diff = float(np.mean(cv2.absdiff(f_pre, f_post)))
                    if diff < 2.2:
                        dup_cuts.append(ct)
                        _rec("warning", "duplicate_jump_cut", f"Frames across cut at {ct:.2f}s are nearly identical (diff={diff:.2f}); check jump cut motivation.", ct, {"action": "merge_or_shift_cut"})

                for w in (source_words or []):
                    ws = float(w.get("start", 0.0))
                    we = float(w.get("end", 0.0))
                    if we - ws >= 0.14 and (ws + 0.05) < ct < (we - 0.05):
                        _rec("warning", "midword_cut_boundary", f"Cut at {ct:.2f}s slices word '{w.get('word', '')}' ({ws:.2f}s-{we:.2f}s).", ct, {"action": "snap_cut_to_silence"})
                        break

            metrics["cut_count"] = len(cuts)
            metrics["duplicate_cut_count"] = len(dup_cuts)
            metrics["flash_cut_count"] = len(flash_cuts)

            # 3. Shot pacing variety & micro-shot detection
            if cuts:
                bounds = [0.0, *cuts, dur]
                shot_durs = [round(b - a, 3) for a, b in zip(bounds, bounds[1:])]
                metrics["min_shot_sec"] = min(shot_durs)
                metrics["median_shot_sec"] = round(float(np.median(shot_durs)), 3)
                metrics["shot_duration_std_sec"] = round(float(np.std(shot_durs)), 3)
                if min(shot_durs) < 0.24:
                    _rec("warning", "micro_shot", f"Shortest shot ({min(shot_durs):.2f}s) is sub-frame/flash length.", None, {"action": "enforce_min_shot_duration"})
                if len(shot_durs) >= 5 and float(np.std(shot_durs)) < 0.22:
                    _rec("warning", "monotonous_pacing", f"Shot durations are overly uniform (std={np.std(shot_durs):.2f}s); vary emotional holds vs quick cuts.", None, {"action": "vary_pacing_arc"})
                native_tl = get_native()
                if native_tl is not None:
                    shot_lumas = []
                    for a, b in zip(bounds, bounds[1:]):
                        sf = _read_small(0.5 * (a + b))
                        shot_lumas.append(float(np.mean(sf)) if sf is not None else 25.0)
                    try:
                        tl_rep = native_tl.evaluate_timeline_structure(bounds, shot_lumas, is_cinema)
                        metrics["rust_timeline_qc"] = tl_rep
                        for item in tl_rep.get("issues") or []:
                            if item["code"] in {"PACING_FATIGUE", "NEAR_BLACK_SHOT"}:
                                _rec("warning", item["code"].lower(), item["detail"], item["t_sec"])
                    except Exception:
                        pass

            # 4. Music & picture synchronization
            if beat_times and cuts:
                offsets_ms = [min(abs(ct - bt) for bt in beat_times) * 1000.0 for ct in cuts]
                within_160 = sum(1 for ms in offsets_ms if ms <= 160.0)
                metrics["mean_beat_offset_ms"] = round(float(np.mean(offsets_ms)), 1)
                metrics["cuts_within_160ms_pct"] = round(100.0 * within_160 / len(cuts), 1)
                if len(cuts) >= 4 and (within_160 / len(cuts)) < 0.35:
                    _rec("warning", "off_beat_cuts", f"Only {metrics['cuts_within_160ms_pct']}% of cuts fall within 160ms of musical accents.", None, {"action": "snap_cuts_to_onsets"})

            # 5. Meaningful ending stability check
            if dur >= 2.5:
                end_a = _read_small(dur - 0.65)
                end_b = _read_small(dur - 0.25)
                if end_a is not None and end_b is not None:
                    metrics["ending_hold_motion"] = round(float(np.mean(cv2.absdiff(end_a, end_b))), 2)
            if playback_review:
                motion = inspect_motion(cap, fps, protected_holds)
                metrics["sequence_motion"] = motion
                for start, end in motion["low_motion_for_review"]:
                    _rec("warning", "low_motion_review",
                         f"Low picture activity from {start:.2f}–{end:.2f}s. Review the performance and pacing.", start)
        finally:
            cap.release()

        # 6. Audio section RMS balance & cut-boundary transient pop detection
        audio_args = ["-ac", "1", "-ar", "8000", "-f", "s16le"]
        if playback_review:
            audio_args = ["-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
                          "-ac", "2", "-ar", str(REVIEW_SAMPLE_RATE), "-f", "f32le"]
        aud = subprocess.run(
            [
                caps.ffmpeg_path, "-nostdin", "-v", "error", "-i", str(video_path),
                "-vn", *audio_args, "pipe:1",
            ],
            capture_output=True,
            timeout=20,
        )
        if playback_review:
            stereo = np.frombuffer(aud.stdout, dtype="<f4").reshape(-1, 2) if aud.returncode == 0 else np.empty((0, 2))
            mono = inspect_mono(stereo)
            metrics["mobile_mono"] = mono
            for window in mono["risky_windows"]:
                _rec("warning", "mobile_mono_cancellation",
                     f"Phone-band mono loses up to {abs(window['worst_loss_db']):.1f} dB here.", window["start_sec"])
            if foley_reference is not None:
                impact = inspect_foley(stereo, foley_reference, fps)
                metrics["verified_foley"] = impact
                if not impact["within_frame"]:
                    _rec("warning", "foley_contact_unconfirmed",
                         "The isolated cue was not confirmed within one output frame of the reviewed contact.",
                         foley_reference.contact_sec)
                if impact["duplicate"]:
                    _rec("warning", "duplicate_foley_attack", "The isolated cue matched more than once near contact.",
                         foley_reference.contact_sec)

        if aud.returncode == 0 and aud.stdout:
            if playback_review:
                pcm, sr = stereo.mean(axis=1), REVIEW_SAMPLE_RATE
            else:
                pcm = np.frombuffer(aud.stdout, dtype=np.int16).astype(np.float32) / 32768.0
                sr = 8000
            if len(pcm) > sr:
                def _sec_db(t0: float, t1: float) -> float:
                    i0, i1 = max(0, int(t0 * sr)), min(len(pcm), int(t1 * sr))
                    if i1 <= i0:
                        return -90.0
                    val = float(np.sqrt(np.mean(pcm[i0:i1] ** 2)))
                    return round(20.0 * math.log10(max(1e-5, val)), 2)

                dur_a = len(pcm) / sr
                open_db = _sec_db(0.0, min(2.0, dur_a))
                body_db = _sec_db(min(2.0, dur_a * 0.2), max(2.2, dur_a - 2.5))
                end_db = _sec_db(max(0.0, dur_a - 2.4), dur_a)
                metrics.update({"opening_rms_db": open_db, "body_rms_db": body_db, "ending_rms_db": end_db})
                if not is_cinema and body_db > -45.0 and open_db < body_db - 18.0:
                    _rec("warning", "weak_opening_audio", f"Opening 2s audio ({open_db:.1f} dB) sits >18 dB below main body ({body_db:.1f} dB).", 0.5, {"action": "trim_opening_silence"})
                if body_db > -45.0 and end_db < body_db - 16.0:
                    _rec("warning", "ending_audio_drop", f"Ending 2.4s audio ({end_db:.1f} dB) drops >16 dB under main body ({body_db:.1f} dB).", max(0.0, dur_a - 2.0), {"action": "balance_ending_audio"})

                # Check instantaneous 20ms RMS step across each cut boundary (detect missing fades / pops)
                half_w = int(0.025 * sr)
                audio_steps: list[float] = []
                recognized_contacts: list[float] = []
                verified = metrics.get("verified_foley") or {}
                confirmed_contact = verified.get("contact_sec") if verified.get("within_frame") and not verified.get("duplicate") else None
                for ct in cuts:
                    ci = int(ct * sr)
                    if ci - half_w >= 0 and ci + half_w < len(pcm):
                        pre_rms = float(np.sqrt(np.mean(pcm[ci - half_w:ci] ** 2)))
                        post_rms = float(np.sqrt(np.mean(pcm[ci:ci + half_w] ** 2)))
                        jump = abs(float(pcm[ci]) - float(pcm[ci - 1]))
                        step_db = abs(20.0 * math.log10(max(1e-4, post_rms) / max(1e-4, pre_rms)))
                        if (pre_rms > 0.015 or post_rms > 0.015) and (step_db > 22.0 or jump > 0.42):
                            if jump <= 0.42 and confirmed_contact is not None and abs(ct - confirmed_contact) <= 1 / fps:
                                recognized_contacts.append(ct)
                            else:
                                audio_steps.append(ct)
                                _rec("warning", "cut_audio_step", f"Abrupt audio step at cut {ct:.2f}s (step={step_db:.1f} dB, sample_jump={jump:.2f}).", ct, {"action": "add_30ms_boundary_fade"})
                metrics["audio_step_cut_count"] = len(audio_steps)
                if recognized_contacts:
                    metrics["audio_steps_at_verified_contacts"] = recognized_contacts
                native_ck = get_native()
                if native_ck is not None and cuts:
                    try:
                        mono_i16 = np.round(np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2")
                        clicks = native_ck.detect_cut_clicks_pcm16(mono_i16.tobytes(), sr, cuts)
                        metrics["rust_cut_clicks"] = clicks
                        for ck in clicks:
                            if ck["risk"] == "high" and not (confirmed_contact is not None and abs(ck["cut_sec"] - confirmed_contact) <= 1 / fps):
                                _rec("warning", "cut_click_risk", f"High sample discontinuity risk at cut {ck['cut_sec']:.2f}s (step={ck['max_step_delta']:.3f}).", ck["cut_sec"], {"action": "add_30ms_boundary_fade"})
                    except Exception:
                        pass

        if diagnostic_png is not None:
            sheet = render_cut_boundary_sheet(
                caps.ffmpeg_path,
                video_path,
                float(metrics.get("rendered_duration_sec") or 0.0),
                Path(diagnostic_png),
                cut_times=cuts,
                words=source_words,
            )
            if sheet is not None:
                metrics["timeline_view_path"] = str(sheet)

        status = "fail" if any(i["severity"] == "error" for i in issues) else ("warnings" if issues else "pass")
        return {
            "status": status,
            "issues": issues,
            "metrics": metrics,
            "remediation_suggestions": suggestions,
        }
