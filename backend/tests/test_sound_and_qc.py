from __future__ import annotations

import json
from pathlib import Path
import subprocess
import wave

from fastapi.testclient import TestClient

from clipflow.config import Settings
from clipflow.core.sound_design import (
    SUPPORTED_SFX,
    SoundDesignConfig,
    build_default_sound_for_style,
    ensure_sfx_wav,
    plan_sfx_events,
)
from clipflow.db.models import Campaign, TranscriptSegment
from clipflow.main import create_app
from clipflow.services.director import EditingDirector


def _make_speech_fixture(path: Path, duration_sec: float = 4.5) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=1280x720:rate=25:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=340:sample_rate=44100:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_procedural_sfx_synthesis_and_planning(tmp_path: Path):
    for kind in SUPPORTED_SFX:
        wav_path = ensure_sfx_wav(kind, tmp_path)
        assert wav_path.exists()
        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getnchannels() == 2
            assert wf.getframerate() == 48000
            assert wf.getnframes() > 2000

    cfg = build_default_sound_for_style("cinematic_editorial")
    assert cfg.sound_design_enabled is True
    events = plan_sfx_events(
        duration_sec=12.0,
        cut_times=[4.2],
        beat_times=[6.5],
        has_hook=True,
        cfg=cfg,
    )
    assert len(events) >= 2
    assert all(0.0 <= ev["t"] < 12.0 for ev in events)


def test_sound_campaign_guardrails_and_compliance_block(tmp_path: Path):
    director = EditingDirector()
    strict_camp = Campaign(
        title="Original Audio Only",
        brand_name="StrictBrand",
        platform="youtube_shorts",
        music_policy="original_only",
        overlay_logo_allowed=True,
        footage_rules="Only approved clips, no outside footage.",
        editing_rules="No added music or sound effects allowed.",
    )
    cfg = SoundDesignConfig(
        sound_design_enabled=True,
        sfx_intensity=0.7,
        whoosh_on_cuts=True,
        ambient_bed_intensity=0.35,
        background_music_path="/tmp/music.wav",
    )
    resolved, reasons = director.apply_sound_guardrails(strict_camp, cfg, preserve_original_edit=False)
    assert resolved.sound_design_enabled is False
    assert resolved.ambient_bed_intensity == 0.0
    assert resolved.background_music_path is None
    assert any("original_only" in r.lower() or "music" in r.lower() or "sound" in r.lower() for r in reasons)


def test_render_with_sound_design_waveform_and_sample_preview(tmp_path: Path):
    data_dir = tmp_path / "data"
    settings = Settings(
        data_dir=data_dir,
        base_dir=Path(__file__).resolve().parents[2],
        allow_paid_gemini=False,
    )
    app = create_app(settings=settings, start_worker=False, use_keyring=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    ctx = app.state.ctx

    src_video = tmp_path / "speech_fixture.mp4"
    _make_speech_fixture(src_video, duration_sec=4.5)
    ingested = client.post(
        "/api/sources/ingest-local",
        json={
            "file_path": str(src_video),
            "permission_verified": True,
            "rights_holder": "ClipFlow Test",
            "license_reference": "MIT-TEST",
        },
    ).json()["source"]

    with ctx.db.session() as session:
        seg = TranscriptSegment(
            source_id=ingested["id"],
            segment_index=0,
            start_sec=0.2,
            end_sec=4.2,
            text="Wait until you hear this unbelievable plot twist at the end!",
            words_json=json.dumps([
                {"word": "Wait", "start": 0.2, "end": 0.6},
                {"word": "until", "start": 0.65, "end": 1.0},
                {"word": "you", "start": 1.05, "end": 1.3},
                {"word": "hear", "start": 1.35, "end": 1.7},
                {"word": "THIS", "start": 1.8, "end": 2.2},
                {"word": "plot", "start": 2.25, "end": 2.6},
                {"word": "twist!", "start": 2.65, "end": 3.2},
            ]),
        )
        session.add(seg)

    created = client.post(
        "/api/clips",
        json={
            "source_id": ingested["id"],
            "title": "Sound Mix Test",
            "trim_start_sec": 0.1,
            "trim_end_sec": 4.2,
            "hook_text": "WAIT FOR THIS",
            "auto_render": False,
            "style_overrides": {
                "subtitle_style": "cinematic_editorial",
                "sound_design": {
                    "sound_design_enabled": True,
                    "sfx_intensity": 0.5,
                    "impact_on_hooks": True,
                    "dialogue_enhance": True,
                    "ambient_bed_intensity": 0.2,
                },
            },
        },
    )
    assert created.status_code == 201, created.text
    clip_id = created.json()["id"]

    wf_resp = client.get(f"/api/clips/{clip_id}/waveform?bins=64")
    assert wf_resp.status_code == 200, wf_resp.text
    wf = wf_resp.json()
    assert len(wf["peaks"]) == 64
    assert max(wf["peaks"]) > 0.2
    assert len(wf["sfx_events"]) >= 1

    rendered = client.post(f"/api/clips/{clip_id}/render?async_job=false&quality=draft")
    assert rendered.status_code == 200, rendered.text
    out_path = Path(rendered.json()["output_video_path"])
    assert out_path.exists() and out_path.stat().st_size > 10000

    # Sample preview route serves real pre-rendered MP4 from repo samples/
    sample_resp = client.get("/api/system/sample-preview/modern_podcast")
    assert sample_resp.status_code == 200
    assert sample_resp.headers["content-type"].startswith("video/mp4")

    # Run automated visual + audio QC on rendered clip
    qc_resp = client.post(f"/api/clips/{clip_id}/qc")
    assert qc_resp.status_code == 200, qc_resp.text
    qc_data = qc_resp.json()
    assert qc_data["status"] in {"pass", "warnings"}
    assert qc_data["metrics"]["width"] == 540
    assert qc_data["metrics"]["height"] == 960
    assert qc_data["metrics"]["audio_rms"] > 0.01

    # Browser renderer renders Luxury Editorial cleanly with Chrome Playwright
    browser_clip = client.post(
        "/api/clips",
        json={
            "source_id": ingested["id"],
            "title": "Browser Graphics Test",
            "trim_start_sec": 0.2,
            "trim_end_sec": 3.5,
            "hook_text": "THE ART OF",
            "hook_style": "title_card",
            "auto_render": False,
            "style_overrides": {
                "graphics_renderer": "browser",
                "subtitle_style": "luxury_editorial",
                "font_family": "Montserrat",
                "secondary_font_family": "Cormorant Garamond",
                "subtitle_primary_color": "#F8FAFC",
                "subtitle_highlight_color": "#D97757",
            },
        },
    )
    assert browser_clip.status_code == 201
    b_id = browser_clip.json()["id"]

    # QC on unrendered clip cleanly returns fail
    qc_unrendered = client.post(f"/api/clips/{b_id}/qc").json()
    assert qc_unrendered["status"] == "fail"
    assert any(i["code"] == "not_rendered" for i in qc_unrendered["issues"])

    b_render = client.post(f"/api/clips/{b_id}/render?async_job=false&quality=draft")
    assert b_render.status_code == 200, b_render.text
    assert b_render.json()["graphics_renderer"] == "browser"
    assert not b_render.json()["graphics_warning"]
    assert Path(b_render.json()["output_video_path"]).exists()

    qc_browser = client.post(f"/api/clips/{b_id}/qc").json()
    assert qc_browser["status"] in {"pass", "warnings"}
    assert "confidence" not in json.dumps(qc_browser).lower()
