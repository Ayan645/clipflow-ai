from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import cv2
import numpy as np
import pytest

from clipflow.db.models import TranscriptSegment
from clipflow.services.editor import (
    _compose_dual_split_frame,
    _is_emphasis_token,
    _render_subtitle_strip,
    compute_punch_zoom_factor,
    get_platform_safe_zone,
)
from clipflow.services.ingestion import probe_media


def test_topic_presets_cover_all_categories_and_distinct_styles(container):
    templates = container.editor.list_templates()
    categories = {t["preset_category"] for t in templates}
    assert {"podcast", "business", "tech", "interview", "entertainment"}.issubset(categories)

    by_name = {t["name"]: t for t in templates}
    assert by_name["Dual-Speaker Podcast Split"]["framing_mode"] == "split_screen"
    assert by_name["Business & Founder Executive"]["punch_in_zoom"] is False
    assert by_name["Business & Founder Executive"]["subtitle_style"] == "clean_caption"
    assert by_name["Tech & B-Roll Deep Dive"]["subtitle_highlight_color"] == "#22D3EE"
    assert by_name["High-Retention Debate"]["punch_in_zoom"] is True


def test_restrained_punch_in_zoom_and_jump_cut_alternation():
    # Disabled returns static 1.0x
    assert compute_punch_zoom_factor(5.0, [], [], enabled=False) == 1.0
    # Alternating slight jump-cut scale steps
    z_seg0 = compute_punch_zoom_factor(0.5, [], [2.0, 4.5], enabled=True)
    z_seg1 = compute_punch_zoom_factor(2.3, [], [2.0, 4.5], enabled=True)
    z_seg2 = compute_punch_zoom_factor(4.7, [], [2.0, 4.5], enabled=True)
    assert z_seg0 == 1.0
    assert z_seg1 > 1.02
    assert z_seg2 == 1.0
    # Long hold pushes gently then caps <= 1.09
    z_hold = compute_punch_zoom_factor(8.0, [1.0], [], enabled=True)
    assert 1.03 <= z_hold <= 1.09


def test_subtitle_emphasis_and_distinct_caption_styles():
    assert _is_emphasis_token("450%", None) is True
    assert _is_emphasis_token("₹5000", None) is True
    assert _is_emphasis_token("mistake", None) is True
    assert _is_emphasis_token("ClipFlow", {"clipflow"}) is True
    assert _is_emphasis_token("usually", None) is False

    sz = get_platform_safe_zone("youtube_shorts")
    words = [{"word": "450%"}, {"word": "secret"}, {"word": "growth"}]
    pill = _render_subtitle_strip(1080, 280, words, 0, "karaoke_pill", 56, "#FFFFFF", "#FACC15", safe_zone=sz)
    clean = _render_subtitle_strip(1080, 280, words, 0, "clean_caption", 56, "#FFFFFF", "#38BDF8", safe_zone=sz)
    # Distinct overlay bounding boxes/dimensions confirm visually distinct typography treatments
    assert pill[2].shape != clean[2].shape or not np.array_equal(pill[2], clean[2])


def test_dual_split_screen_compositor_and_real_render(container, tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg required")

    # Compose 1280x720 source with bright blue left half and bright amber right half
    src_mp4 = tmp_path / "two_speakers_colors.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=#1d4ed8:s=640x720:d=3.5:r=24",
            "-f", "lavfi", "-i", "color=c=#d97706:s=640x720:d=3.5:r=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.5:sample_rate=48000",
            "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
            "-map", "[v]", "-map", "2:a",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )

    ing = container.ingestion.ingest_local_file(src_mp4, permission_verified=True)
    src_id = ing["source"]["id"]
    templates = {t["name"]: t for t in container.editor.list_templates()}
    split_tpl = templates["Dual-Speaker Podcast Split"]

    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        template_id=split_tpl["id"],
        title="Split Screen Sample",
        trim_start_sec=0.0,
        trim_end_sec=3.2,
    )
    rendered = container.editor.render_clip(clip["id"], quality="final")
    assert rendered["layout_used"] == "split_screen"
    assert rendered["width"] == 1080 and rendered["height"] == 1920

    # Sample mid frame from rendered MP4: top pane must be predominantly blue, bottom predominantly amber
    cap = cv2.VideoCapture(rendered["output_video_path"])
    cap.set(cv2.CAP_PROP_POS_FRAMES, 24)
    ok, frame = cap.read()
    cap.release()
    assert ok and frame is not None
    top_mean = frame[300:600, 300:780].mean(axis=(0, 1))      # BGR -> B > R
    bot_mean = frame[1300:1600, 300:780].mean(axis=(0, 1))   # BGR -> R > B
    assert top_mean[0] > top_mean[2] + 60
    assert bot_mean[2] > bot_mean[0] + 60


def test_broll_cutaway_draft_preview_vs_final_approval_gate(container, sample_video_path: Path, tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg required")

    # Licensed bright green B-roll clip
    broll_mp4 = tmp_path / "licensed_broll.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=#16a34a:s=1280x720:d=2.0:r=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(broll_mp4),
        ],
        check=True,
        capture_output=True,
    )

    ing_main = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    src_id = ing_main["source"]["id"]

    # Reject unverified B-roll if tracked as an unverified source
    unverified_broll = tmp_path / "unverified_broll.mp4"
    shutil.copyfile(broll_mp4, unverified_broll)
    container.ingestion.ingest_local_file(unverified_broll, permission_verified=False)

    bad_clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        title="Unverified B-Roll",
        trim_start_sec=0.0,
        trim_end_sec=3.5,
        broll_path=str(unverified_broll),
        broll_start_sec=0.8,
        broll_end_sec=2.0,
    )
    with pytest.raises(ValueError, match="verified usage permissions"):
        container.editor.render_clip(bad_clip["id"], quality="draft")

    # Verified licensed B-roll + fast draft preview -> approval blocked until final 1080p render
    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        title="Tech B-Roll Clip",
        trim_start_sec=0.0,
        trim_end_sec=3.6,
        broll_path=str(broll_mp4),
        broll_start_sec=0.8,
        broll_end_sec=2.4,
    )
    draft_res = container.editor.render_clip(clip["id"], quality="draft")
    assert draft_res["render_quality"] == "draft"
    assert draft_res["width"] == 540 and draft_res["height"] == 960
    assert Path(draft_res["output_video_path"]).exists()

    # Check mid B-roll frame (at ~1.6s) actually rendered green B-roll
    cap = cv2.VideoCapture(draft_res["output_video_path"])
    cap.set(cv2.CAP_PROP_POS_MSEC, 1600.0)
    ok, bframe = cap.read()
    cap.release()
    assert ok and bframe is not None
    bgr = bframe[250:550, 120:420].mean(axis=(0, 1))
    assert bgr[1] > bgr[0] + 40 and bgr[1] > bgr[2] + 40

    # Validation MUST block approving a draft preview
    val_draft = container.review.validate_compliance(clip["id"])
    assert val_draft["passed"] is False
    assert any(c["rule_id"] == "vertical_format" and c["severity"] == "error" for c in val_draft["checks"])

    # Upgrade to final 1080x1920 render -> passes vertical check & cleans stale draft
    final_res = container.editor.render_clip(clip["id"], quality="final")
    assert final_res["render_quality"] == "final"
    assert final_res["width"] == 1080 and final_res["height"] == 1920
    assert not Path(draft_res["output_video_path"]).exists()

    val_final = container.review.validate_compliance(clip["id"])
    assert val_final["passed"] is True


def test_moment_scoring_considers_hook_delivery_payoff_and_disclaimer(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add_all([
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=2.6,
                text="Why do 90% of podcasters miss this mistake?",
                words_json=json.dumps([
                    {"word": "Why", "start": 0.1, "end": 0.4},
                    {"word": "do", "start": 0.4, "end": 0.7},
                    {"word": "90%", "start": 0.7, "end": 1.0},
                    {"word": "of", "start": 1.0, "end": 1.2},
                    {"word": "podcasters", "start": 1.2, "end": 1.7},
                    {"word": "miss", "start": 1.7, "end": 2.0},
                    {"word": "this", "start": 2.0, "end": 2.3},
                    {"word": "mistake?", "start": 2.3, "end": 2.6},
                ]),
            ),
            TranscriptSegment(
                source_id=src_id,
                segment_index=1,
                start_sec=2.7,
                end_sec=6.2,
                text="That's why the real secret doubles creator revenue.",
                words_json=json.dumps([
                    {"word": "That's", "start": 2.7, "end": 3.1},
                    {"word": "why", "start": 3.1, "end": 3.4},
                    {"word": "the", "start": 3.4, "end": 3.7},
                    {"word": "real", "start": 3.7, "end": 4.1},
                    {"word": "secret", "start": 4.1, "end": 4.6},
                    {"word": "doubles", "start": 4.6, "end": 5.1},
                    {"word": "creator", "start": 5.1, "end": 5.6},
                    {"word": "revenue.", "start": 5.6, "end": 6.2},
                ]),
            ),
        ])

    res = container.moments.detect_moments(src_id, min_duration_sec=5, max_duration_sec=10, use_gemini=False)
    assert len(res["created_moment_ids"]) >= 1
    moments = container.moments.list_moments(source_id=src_id)
    top = moments[0]
    assert top["score_is_estimate"] is True
    assert "estimate" in top["score_note"].lower()
    assert len(top["suggested_description"]) > 5
