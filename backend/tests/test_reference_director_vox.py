from __future__ import annotations

import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from clipflow.config import Settings
from clipflow.core.podcast_director import plan_podcast_camera_shots
from clipflow.core.reference_dna import analyze_reference_video
from clipflow.core.typography import group_semantic_phrases, render_editorial_subtitle_strip
from clipflow.core.vox_graphics import plan_vox_callouts, render_vox_callout_overlay
from clipflow.db.models import TranscriptSegment
from clipflow.main import create_app
from clipflow.services.editor import KeepSegment


def _make_dual_podcast_fixture(path: Path, duration_sec: float = 6.0) -> None:
    # Left blue panel (speaker A) + Right amber panel (speaker B) + bottom dark banner strip
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=1280x720:rate=24:duration={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=340:sample_rate=44100:duration={duration_sec}",
            "-vf",
            "drawbox=x=0:y=590:w=1280:h=130:color=black@0.95:t=fill",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_single_word_caption_mode_and_vox_graphics(tmp_path: Path):
    words = [
        {"word": "How", "start": 0.0, "end": 0.3},
        {"word": "did", "start": 0.32, "end": 0.55},
        {"word": "it", "start": 0.6, "end": 0.78},
        {"word": "take", "start": 0.8, "end": 1.1},
        {"word": "21%", "start": 2.4, "end": 2.9},
        {"word": "LONGER?", "start": 3.0, "end": 3.6},
    ]
    cues = group_semantic_phrases(words, style="modern_podcast", caption_mode="single_word")
    assert len(cues) == 6
    assert all(len(c["words"]) == 1 for c in cues)

    img, _ = render_editorial_subtitle_strip(
        1080, 320, cues[5]["words"], 0, "modern_podcast", 68, "#FFFFFF", "#D4F44B",
        safe_left=64, safe_right=920,
    )
    assert img.size == (1080, 320)

    vox_events = plan_vox_callouts(words, out_duration=8.0, hook_duration_sec=1.5)
    assert any("21%" in ev.headline for ev in vox_events)
    if vox_events:
        card = render_vox_callout_overlay(1080, 1920, vox_events[0], t_out=vox_events[0].start_sec + 0.3)
        assert card is not None and card.size == (1080, 1920)


def test_reference_dna_banner_detection_and_api(tmp_path: Path):
    ref_mp4 = tmp_path / "ref_banner.mp4"
    _make_dual_podcast_fixture(ref_mp4, duration_sec=4.0)
    dna = analyze_reference_video(ref_mp4)
    assert dna["measured"]["persistent_lower_banner"]["detected"] is True
    assert dna["measured"]["persistent_lower_banner"]["banner_top_pct"] < 0.90
    assert len(dna["unknown_or_unrecoverable"]) >= 2

    app = create_app(
        settings=Settings(data_dir=tmp_path / "data", base_dir=Path(__file__).resolve().parents[2]),
        start_worker=False,
        use_keyring=False,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    resp = client.post(
        "/api/templates/analyze-reference",
        json={"file_path": str(ref_mp4), "save_as_template_name": "Ref DNA Test Preset"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["saved_template"]["name"] == "Ref DNA Test Preset"
    assert payload["analysis"]["style_dna"]["caption_timing_mode"] == "unknown"

    # Verify smart podcast camera planner skips banner and yields structured shots
    keeps = [KeepSegment(src_start=0.0, src_end=4.0, out_start=0.0, out_end=4.0)]
    words = [
        {"word": "Hello", "start": 0.2, "end": 0.7},
        {"word": "world!", "start": 0.8, "end": 1.5},
        {"word": "Folder", "start": 2.1, "end": 2.7},
        {"word": "structure.", "start": 2.8, "end": 3.5},
    ]
    framing = {"cx_samples": [0.25]*12, "left_samples": [0.25]*12, "right_samples": [0.75]*12, "dual_speaker_ratio": 0.9, "dt": 0.33}
    plan = plan_podcast_camera_shots(ref_mp4, keeps, words, framing, crop_mode="auto_podcast_director", out_duration=4.0)
    assert plan["banner"]["detected"] is True
    assert plan["crop_bottom_limit"] == 1.0
    assert plan["shots"][0].shot_type == "wide_twoshot"
    assert len(plan["shots"]) >= 1
