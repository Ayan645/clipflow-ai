"""Render before-and-after 1080x1920 sample videos showcasing ClipFlow AI's Premiere/AE aesthetic upgrade."""

from __future__ import annotations

import json
from pathlib import Path
import resource
import subprocess
import sys
import time

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from clipflow.config import Settings
from clipflow.container import AppContainer
from clipflow.db.models import SourceMedia, TranscriptSegment


SAMPLES_DIR = REPO_ROOT / "samples"
ARTIFACT_FRAMES_DIR = Path(
    "/Users/ayeshamasroorsheikh/.gemini/antigravity/brain/417d5c3f-8ea1-4a6c-888e-cfbb6d56854b/aesthetic_samples"
)


def _generate_cinematic_studio_source(out_path: Path, duration_sec: float = 4.2, fps: float = 24.0) -> None:
    """Create a rich, moody 1280x720 talking-head studio fixture with highlight bokeh for optical testing."""
    w, h = 1280, 720
    n_frames = int(round(duration_sec * fps))
    raw_avi = out_path.with_suffix(".tmp.mp4")

    writer = cv2.VideoWriter(str(raw_avi), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    # Precompute moody studio backdrop (warm practical lamp top-left, deep teal shadows right, specular bokeh)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / w
    ny = yy / h

    bg = np.zeros((h, w, 3), dtype=np.float32)
    # Deep cinematic teal-slate room + warm key light on speaker side + practical rim lamp top-left
    lamp = np.exp(-(((nx - 0.16) / 0.10) ** 2 + ((ny - 0.22) / 0.14) ** 2))
    rim = np.exp(-(((nx - 0.78) / 0.24) ** 2 + ((ny - 0.36) / 0.32) ** 2))
    bg[:, :, 0] = 34 + (1.0 - ny) * 28 + lamp * 70 + rim * 20
    bg[:, :, 1] = 28 + (1.0 - ny) * 24 + lamp * 155 + rim * 48
    bg[:, :, 2] = 24 + (1.0 - ny) * 20 + lamp * 225 + rim * 88
    # Specular bulb highlight (triggers genuine red-orange optical halation + bloom!)
    cv2.circle(bg, (int(w * 0.16), int(h * 0.22)), 24, (238, 245, 255), -1)
    cv2.circle(bg, (int(w * 0.86), int(h * 0.18)), 16, (215, 232, 248), -1)
    bg_u8 = np.clip(bg, 0, 255).astype(np.uint8)

    for i in range(n_frames):
        t = i / fps
        frame = bg_u8.copy()
        # Subtle breathing motion on speaker silhouette + warm skin-toned face for active speaker tracking
        sway = int(round(12 * np.sin(t * 1.4)))
        cx = w // 2 + sway
        cy_head = int(h * 0.39)
        # Shoulders
        cv2.ellipse(frame, (cx, int(h * 0.84)), (175, 195), 0, 0, 360, (36, 40, 48), -1)
        # Head with warm key-lit gradient
        cv2.ellipse(frame, (cx, cy_head), (72, 92), 0, 0, 360, (124, 152, 196), -1)
        cv2.ellipse(frame, (cx - 18, cy_head - 10), (42, 62), 0, 0, 360, (152, 178, 218), -1)
        # Subtle eyes & mouth motion for lip tracking realism
        cv2.circle(frame, (cx - 24, cy_head - 12), 7, (34, 34, 42), -1)
        cv2.circle(frame, (cx + 22, cy_head - 12), 7, (34, 34, 42), -1)
        mouth_h = 4 + int(abs(5 * np.sin(t * 11.0)))
        cv2.ellipse(frame, (cx, cy_head + 34), (20, mouth_h), 0, 0, 360, (55, 62, 95), -1)
        # Crisp bright shirt highlight along shoulder seam
        cv2.line(frame, (cx - 95, int(h * 0.65)), (cx - 12, int(h * 0.62)), (225, 230, 238), 6)
        writer.write(frame)
    writer.release()

    # Mux clean synthetic warm baritone speech tone into final source fixture
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(raw_avi),
            "-f", "lavfi", "-i", f"sine=f=220:d={duration_sec}:r=48000",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            str(out_path),
        ],
        capture_output=True,
        check=True,
    )
    raw_avi.unlink(missing_ok=True)


def _generate_gaming_vod_source(out_path: Path, duration_sec: float = 4.2, fps: float = 24.0) -> None:
    """Create a 1280x720 gaming livestream fixture with top-left facecam box and action gameplay field."""
    w, h = 1280, 720
    n_frames = int(round(duration_sec * fps))
    raw_avi = out_path.with_suffix(".tmp.mp4")
    writer = cv2.VideoWriter(str(raw_avi), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))

    for i in range(n_frames):
        t = i / fps
        frame = np.zeros((h, w, 3), dtype=np.uint8)
        frame[:, :] = (28, 22, 16)  # dark tactical HUD arena
        # Dynamic horizon & neon crosshair grid motion
        cv2.line(frame, (0, 390), (w, 390), (65, 110, 145), 2)
        target_x = int(w * 0.56 + 110 * np.sin(t * 2.1))
        cv2.rectangle(frame, (target_x - 45, 270), (target_x + 45, 450), (45, 85, 210), -1)
        cv2.circle(frame, (w // 2, h // 2), 26, (90, 235, 250), 2)
        cv2.line(frame, (w // 2 - 42, h // 2), (w // 2 + 42, h // 2), (90, 235, 250), 2)
        # Simulated HUD bars top-right & bottom-left
        cv2.rectangle(frame, (980, 32), (1240, 88), (22, 32, 46), -1)
        cv2.putText(frame, "ROUND 11  |  1V4 CLUTCH", (995, 66), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (120, 240, 255), 1, cv2.LINE_AA)
        # Corner streamer facecam inset (top-left x=36..300, y=36..240)
        cv2.rectangle(frame, (32, 32), (304, 244), (35, 215, 245), 3)
        cv2.rectangle(frame, (36, 36), (300, 240), (34, 42, 58), -1)
        cv2.ellipse(frame, (168, 215), (72, 58), 0, 0, 360, (48, 54, 72), -1)
        cv2.ellipse(frame, (168, 126), (38, 48), 0, 0, 360, (132, 162, 204), -1)
        cv2.circle(frame, (154, 116), 4, (32, 32, 38), -1)
        cv2.circle(frame, (182, 116), 4, (32, 32, 38), -1)
        cv2.ellipse(frame, (168, 146), (12, 5 + int(abs(4 * np.sin(t * 10)))), 0, 0, 360, (55, 60, 92), -1)
        writer.write(frame)
    writer.release()

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(raw_avi),
            "-f", "lavfi", "-i", f"sine=f=320:d={duration_sec}:r=48000",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            str(out_path),
        ],
        capture_output=True,
        check=True,
    )
    raw_avi.unlink(missing_ok=True)


def main() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    ARTIFACT_FRAMES_DIR.mkdir(parents=True, exist_ok=True)

    tmp_data = Path("/tmp/clipflow_aesthetic_bench")
    if tmp_data.exists():
        import shutil
        shutil.rmtree(tmp_data)
    tmp_data.mkdir(parents=True, exist_ok=True)

    settings = Settings(data_dir=tmp_data, base_dir=REPO_ROOT)
    ctx = AppContainer(settings=settings, use_keyring=False)

    studio_src_mp4 = tmp_data / "studio_source.mp4"
    gaming_src_mp4 = tmp_data / "gaming_source.mp4"
    _generate_cinematic_studio_source(studio_src_mp4, duration_sec=4.2)
    _generate_gaming_vod_source(gaming_src_mp4, duration_sec=4.2)

    ing_studio = ctx.ingestion.ingest_local_file(str(studio_src_mp4), permission_verified=True, rights_holder="Sample Studio")
    ing_gaming = ctx.ingestion.ingest_local_file(str(gaming_src_mp4), permission_verified=True, rights_holder="Sample Gaming")
    studio_id = ing_studio["source"]["id"]
    gaming_id = ing_gaming["source"]["id"]

    # Insert crisp timed transcript words so real word-level editorial subtitles render synchronously
    studio_words = [
        {"word": "Nobody", "start": 0.25, "end": 0.65},
        {"word": "tells", "start": 0.65, "end": 1.00},
        {"word": "you", "start": 1.00, "end": 1.35},
        {"word": "THIS", "start": 1.35, "end": 1.85},
        {"word": "PART.", "start": 1.85, "end": 2.45},
        {"word": "Trust", "start": 2.55, "end": 2.95},
        {"word": "the", "start": 2.95, "end": 3.25},
        {"word": "process.", "start": 3.25, "end": 3.90},
    ]
    gaming_words = [
        {"word": "BRO", "start": 0.30, "end": 0.65},
        {"word": "CLUTCHED", "start": 0.65, "end": 1.25},
        {"word": "THAT", "start": 1.25, "end": 1.65},
        {"word": "WHAT?!", "start": 1.65, "end": 2.25},
        {"word": "Insane", "start": 2.35, "end": 2.85},
        {"word": "shot!", "start": 2.85, "end": 3.60},
    ]
    with ctx.db.session() as session:
        session.add(TranscriptSegment(
            source_id=studio_id, segment_index=0, start_sec=0.0, end_sec=4.1,
            text=" ".join(w["word"] for w in studio_words), words_json=json.dumps(studio_words),
        ))
        session.add(TranscriptSegment(
            source_id=gaming_id, segment_index=0, start_sec=0.0, end_sec=4.1,
            text=" ".join(w["word"] for w in gaming_words), words_json=json.dumps(gaming_words),
        ))
        for sid in (studio_id, gaming_id):
            row = session.get(SourceMedia, sid)
            if row:
                row.transcription_status = "completed"

    tpls = {t["name"]: t["id"] for t in ctx.editor.list_templates()}

    specs = [
        {
            "file": "before_legacy_karaoke.mp4",
            "source_id": studio_id,
            "template_id": tpls["Modern Podcast"],
            "title": "BEFORE: Generic Yellow Karaoke Box",
            "hook_text": None,
            "hook_style": "none",
            "style_overrides": {
                "subtitle_style": "karaoke_pill",
                "subtitle_highlight_color": "#FACC15",
                "effects": {"preserve_original_edit": True},
            },
        },
        {
            "file": "after_modern_podcast.mp4",
            "source_id": studio_id,
            "template_id": tpls["Modern Podcast"],
            "title": "AFTER: Modern Podcast Clean Hierarchy",
            "hook_text": "WHY CREATORS BURN OUT",
            "hook_style": "animated_headline",
            "hook_duration_sec": 2.0,
            "style_overrides": None,
        },
        {
            "file": "after_cinematic_editorial.mp4",
            "source_id": studio_id,
            "template_id": tpls["Cinematic Editorial"],
            "title": "AFTER: Cinematic Editorial + 35mm Grain",
            "hook_text": "IT CHANGES EVERYTHING",
            "hook_style": "title_card",
            "hook_duration_sec": 2.0,
            "style_overrides": None,
        },
        {
            "file": "after_documentary.mp4",
            "source_id": studio_id,
            "template_id": tpls["Documentary"],
            "title": "AFTER: Documentary Restraint",
            "hook_text": "THE HIDDEN SHIFT",
            "hook_style": "animated_headline",
            "hook_duration_sec": 1.8,
            "style_overrides": None,
        },
        {
            "file": "after_luxury_editorial.mp4",
            "source_id": studio_id,
            "template_id": tpls["Luxury Editorial"],
            "title": "AFTER: Luxury Editorial Underline",
            "hook_text": "THE ART OF FOCUS",
            "hook_style": "title_card",
            "hook_duration_sec": 2.0,
            "style_overrides": None,
        },
        {
            "file": "after_vintage_film.mp4",
            "source_id": studio_id,
            "template_id": tpls["Vintage Film"],
            "title": "AFTER: Vintage 16mm Halation & Burn",
            "hook_text": "TRUST THE PROCESS",
            "hook_style": "title_card",
            "hook_duration_sec": 1.8,
            "style_overrides": {
                "effects": {
                    "film_grain_style": "16mm",
                    "film_grain_intensity": 0.40,
                    "halation_intensity": 0.42,
                    "bloom_intensity": 0.18,
                    "light_leak_intensity": 0.28,
                    "film_burn_intensity": 0.72,
                    "vignette_intensity": 0.30,
                    "gate_weave_intensity": 0.14,
                    "color_grade_preset": "vintage_70s",
                }
            },
        },
        {
            "file": "after_streamer_reaction.mp4",
            "source_id": studio_id,
            "template_id": tpls["Streamer Reaction"],
            "title": "AFTER: Streamer Reaction Impact",
            "hook_text": "BRO DID WHAT?!",
            "hook_style": "animated_headline",
            "hook_duration_sec": 1.8,
            "style_overrides": None,
        },
        {
            "file": "after_kinetic_typography.mp4",
            "source_id": studio_id,
            "template_id": tpls["Kinetic Typography"],
            "title": "AFTER: Kinetic Type + Film Burn Beat",
            "hook_text": "WATCH THIS MOMENT",
            "hook_style": "animated_headline",
            "hook_duration_sec": 1.8,
            "style_overrides": {
                "effects": {
                    "film_burn_intensity": 0.65,
                    "motion_blur_intensity": 0.40,
                    "color_grade_preset": "clean_commercial",
                }
            },
        },
        {
            "file": "after_emotional_storytelling.mp4",
            "source_id": studio_id,
            "template_id": tpls["Emotional Storytelling"],
            "title": "AFTER: Emotional Storytelling Serif",
            "hook_text": "MOMENTS THAT STAY",
            "hook_style": "title_card",
            "hook_duration_sec": 2.0,
            "style_overrides": None,
        },
        {
            "file": "after_gaming_facecam_split.mp4",
            "source_id": gaming_id,
            "template_id": tpls["Gaming VOD Split"],
            "title": "AFTER: Gaming Facecam + Gameplay Split",
            "hook_text": "1V4 CLUTCH ENDING",
            "hook_style": "animated_headline",
            "hook_duration_sec": 1.9,
            "style_overrides": None,
        },
    ]

    report: list[dict] = []
    # Measure single-frame preview speed on clip #2 once ready
    for spec in specs:
        c = ctx.editor.create_clip_from_moment(
            source_id=spec["source_id"],
            template_id=spec["template_id"],
            title=spec["title"],
            trim_start_sec=0.0,
            trim_end_sec=4.0,
            hook_text=spec["hook_text"],
            hook_style=spec["hook_style"],
            hook_duration_sec=spec.get("hook_duration_sec", 2.0),
            style_overrides=spec["style_overrides"],
            render_quality="final",
        )
        t0 = time.perf_counter()
        res = ctx.editor.render_clip(c["id"], quality="final")
        dt = round(time.perf_counter() - t0, 3)

        # Measure live single-frame preview response time on final clip
        t_pv0 = time.perf_counter()
        _ = ctx.editor.render_preview_frame(c["id"], time_offset_sec=1.6, preview_width=540)
        pv_ms = round((time.perf_counter() - t_pv0) * 1000.0, 1)

        out_dest = SAMPLES_DIR / spec["file"]
        Path(res["output_video_path"]).replace(out_dest)

        # Extract two representative still frames (t=0.75s hook/onset, t=1.8s mid-subtitle)
        stem = out_dest.stem
        for label, ts in (("hook", 0.75), ("mid", 1.80)):
            png_out = ARTIFACT_FRAMES_DIR / f"{stem}_{label}.png"
            subprocess.run(
                ["ffmpeg", "-y", "-ss", str(ts), "-i", str(out_dest), "-frames:v", "1", str(png_out)],
                capture_output=True,
                check=True,
            )

        rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024), 1)
        row = {
            "file": spec["file"],
            "title": spec["title"],
            "resolution": f"{res['width']}x{res['height']}",
            "duration_sec": res["duration_sec"],
            "render_time_sec": dt,
            "preview_frame_ms": pv_ms,
            "encoder_used": res["encoder_used"],
            "layout_used": res["layout_used"],
            "size_kb": round(out_dest.stat().st_size / 1024.0, 1),
            "peak_rss_mb": rss_mb,
        }
        report.append(row)
        print(f"Rendered {spec['file']} in {dt}s ({res['layout_used']}, {res['encoder_used']}, preview={pv_ms}ms, rss={rss_mb}MB)")

    (SAMPLES_DIR / "aesthetic-benchmark-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
