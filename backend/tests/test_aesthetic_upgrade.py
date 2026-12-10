from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

from fastapi.testclient import TestClient
import numpy as np

from clipflow.config import Settings
from clipflow.container import AppContainer
from clipflow.core.effects import (
    EffectsConfig,
    EffectsProcessor,
    build_default_effects_for_style,
    load_cube_lut,
)
from clipflow.core.typography import (
    group_semantic_phrases,
    render_editorial_subtitle_strip,
    render_hook_overlay,
)
from clipflow.db.models import Campaign, MomentCandidate
from clipflow.main import create_app
from clipflow.services.director import EditingDirector
from clipflow.services.moments import analyze_audio_dynamics


ALL_TEN_SIGNATURE_STYLES = [
    "cinematic_editorial",
    "modern_podcast",
    "documentary",
    "minimalist",
    "luxury_editorial",
    "vintage_film",
    "streamer_reaction",
    "gaming",
    "kinetic_typography",
    "emotional_storytelling",
]


def _make_landscape_vod_fixture(path: Path, duration_sec: float = 8.0) -> None:
    """Create a 1280x720 fixture with corner facecam inset + speech audio tones."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f", "lavfi", "-i", f"color=c=#182436:s=1280x720:r=24:d={duration_sec}",
        "-f", "lavfi", "-i", f"color=c=#c89d7c:s=260x200:r=24:d={duration_sec}",
        "-f", "lavfi", "-i", f"sine=f=240:d={duration_sec}:r=48000",
        "-filter_complex", "[0:v][1:v]overlay=40:40:shortest=1,format=yuv420p[v]",
        "-map", "[v]",
        "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_all_ten_subtitle_presets_and_hook_overlay_render():
    words = [
        {"word": "Nobody", "start": 0.0, "end": 0.3},
        {"word": "ever", "start": 0.3, "end": 0.6},
        {"word": "tells", "start": 0.6, "end": 0.9},
        {"word": "you", "start": 0.9, "end": 1.2},
        {"word": "THIS.", "start": 1.2, "end": 1.7},
    ]
    phrases = group_semantic_phrases(words, style="modern_podcast", max_words=5)
    assert len(phrases) >= 1 and phrases[0]["words"][0]["word"] == "Nobody"
    assert phrases[-1]["words"][-1]["word"] == "THIS."

    for style in ALL_TEN_SIGNATURE_STYLES:
        img, anchor_y = render_editorial_subtitle_strip(
            1080,
            320,
            words,
            active_word_idx=4,
            style=style,
            font_size=56,
            primary_color="#F8FAFC",
            highlight_color="#EAB308",
            safe_left=64,
            safe_right=920,
            anim_progress=0.8,
            bg_luminance=210.0,  # trigger auto-contrast scrim check
            auto_contrast=True,
        )
        arr = np.array(img)
        assert arr.shape == (320, 1080, 4)
        assert int(arr[:, :, 3].max()) > 0
        assert anchor_y >= 0

    # Devanagari fallback test
    hindi_words = [
        {"word": "असली", "start": 0.0, "end": 0.4},
        {"word": "सच्चाई", "start": 0.4, "end": 0.9},
        {"word": "यहाँ", "start": 0.9, "end": 1.3},
        {"word": "है।", "start": 1.3, "end": 1.8},
    ]
    hi_img, _ = render_editorial_subtitle_strip(
        1080, 320, hindi_words, 1, "modern_podcast", 54, "#FFFFFF", "#D9F99D", safe_left=64, safe_right=920
    )
    assert int(np.array(hi_img)[:, :, 3].max()) > 0

    for h_style in ("animated_headline", "title_card"):
        h_img = render_hook_overlay(
            1080,
            1920,
            "BRO DID WHAT?!",
            h_style,
            t_out=0.6,
            hook_duration_sec=2.5,
        )
        assert h_img is not None
        assert int(np.array(h_img)[:, :, 3].max()) > 0


def test_cinematic_effects_preserve_mode_beat_burns_and_cube_lut(tmp_path: Path):
    base = np.full((320, 180, 3), 90, dtype=np.uint8)
    base[40:100, 40:120] = (230, 235, 245)  # bright highlight patch for halation

    # Preserve mode must leave pixels byte-identical
    cfg_off = EffectsConfig(
        film_grain_style="16mm",
        film_grain_intensity=0.8,
        halation_intensity=0.9,
        film_burn_intensity=1.0,
        preserve_original_edit=True,
    )
    proc_off = EffectsProcessor(180, 320, 24.0, 10.0, cfg_off, beat_times=[2.0])
    assert np.array_equal(proc_off.apply_to_frame(base.copy(), 0, 2.0), base)

    # Active optical effects + sparse beat film burns (fire at beat=2.0, quiet at t=6.0)
    cfg_on = build_default_effects_for_style("vintage_film")
    proc_on = EffectsProcessor(180, 320, 24.0, 10.0, cfg_on, beat_times=[2.0])
    at_beat = proc_on.apply_to_frame(base.copy(), 0, 2.0)
    off_beat = proc_on.apply_to_frame(base.copy(), 0, 6.0)
    assert float(np.mean(at_beat[:, :, 2])) > float(np.mean(off_beat[:, :, 2])) + 2.0

    # Parse and apply synthetic 3D .cube LUT (size=2 warm shift)
    cube_path = tmp_path / "warm_test.cube"
    lines = ["TITLE \"WarmTest\"", "LUT_3D_SIZE 2"]
    for b in (0.0, 1.0):
        for g in (0.0, 1.0):
            for r in (0.0, 1.0):
                lines.append(f"{min(1.0, r + 0.15 if r < 0.9 else 1.0):.2f} {g:.2f} {b * 0.7:.2f}")
    cube_path.write_text("\n".join(lines), encoding="utf-8")
    parsed = load_cube_lut(cube_path)
    assert parsed.is_3d and parsed.size == 2

    cfg_lut = EffectsConfig(color_lut_path=str(cube_path))
    proc_lut = EffectsProcessor(180, 320, 24.0, 4.0, cfg_lut)
    graded = proc_lut.apply_to_frame(base.copy(), 0, 1.0)
    assert int(graded[:, :, 2].mean()) > int(base[:, :, 2].mean())
    assert int(graded[:, :, 0].mean()) < int(base[:, :, 0].mean())


def test_editing_director_campaign_guardrails_and_streamer_dynamics(tmp_path: Path):
    director = EditingDirector()
    # Restricted campaign forbids effects, grading, overlays, and B-roll
    camp = Campaign(
        title="Strict Brand Podcast Clips",
        brand_name="StrictCo",
        platform="youtube_shorts",
        content_category="podcast",
        footage_rules="Original footage only. No outside footage or B-roll.",
        editing_rules="No filters, no color grading, no visual effects.",
        overlay_logo_allowed=False,
    )
    eff_in = build_default_effects_for_style("vintage_film")
    eff_out, broll_ok, overlay_ok, punch_ok, overrides = director.apply_campaign_guardrails(
        camp, eff_in, allow_broll=True, overlay_allowed=True, punch_in_zoom=True
    )
    assert eff_out.preserve_original_edit is True
    assert eff_out.has_any_effect() is False
    assert broll_ok is False
    assert overlay_ok is False
    assert punch_ok is False
    assert len(overrides) >= 2

    # Streamer audio burst detector catches laughter/shouting reaction spikes
    bins = [0.12] * 20 + [0.95, 0.91, 0.88] + [0.14] * 10
    dyn = analyze_audio_dynamics(bins, start_sec=8.0, end_sec=14.0, bin_sec=0.5)
    assert dyn["crest_ratio"] >= 2.5
    assert int(dyn["burst_count"]) >= 2

    # Director steers gaming VOD cleanly
    gaming_camp = Campaign(
        title="Valorant India Clip Challenge",
        brand_name="ValorantHub",
        platform="youtube_shorts",
        content_category="gaming",
    )
    moment = MomentCandidate(
        source_id=1,
        start_sec=0.0,
        end_sec=25.0,
        duration_sec=25.0,
        category="gaming",
        hook_line="Bro clutched that one vs four round cleanly",
        verbatim_transcript="Bro clutched that one vs four round cleanly against the full squad!",
    )
    decision = director.direct_clip(campaign=gaming_camp, moment=moment, energy_bins=bins)
    assert decision.subtitle_style == "gaming"
    assert decision.framing_mode == "gaming_facecam_top"
    assert len(decision.hook_text.split()) <= 6


def test_live_preview_frame_batch_template_font_route_and_gaming_render(tmp_path: Path):
    data_dir = tmp_path / "data"
    settings = Settings(data_dir=data_dir, base_dir=Path(__file__).resolve().parents[2])
    app = create_app(settings=settings, start_worker=False, use_keyring=False)
    client = TestClient(app, base_url="http://127.0.0.1")

    # Check OFL font serving + signature templates seeded cleanly
    font_res = client.get("/api/system/fonts/Inter.ttf")
    assert font_res.status_code == 200
    assert len(font_res.content) > 10000

    templates = client.get("/api/templates").json()
    tpl_names = {t["name"]: t for t in templates}
    assert tpl_names["Modern Podcast"]["is_default"] is True
    for expected_name in (
        "Cinematic Editorial",
        "Luxury Editorial",
        "Vintage Film",
        "Streamer Reaction",
        "Gaming VOD Split",
        "Kinetic Typography",
        "Emotional Storytelling",
    ):
        assert expected_name in tpl_names

    # Ingest fixture and test category campaign filter + preview-frame + batch apply_template + gaming render
    src_mp4 = tmp_path / "gaming_vod_fixture.mp4"
    _make_landscape_vod_fixture(src_mp4, duration_sec=6.0)

    c_resp = client.post(
        "/api/campaigns",
        json={
            "title": "Streamer Gaming Clips India",
            "brand_name": "CreatorPlay",
            "platform": "youtube_shorts",
            "content_category": "gaming",
            "cpm_usd": 4.0,
            "total_budget_usd": 1000.0,
            "remaining_budget_usd": 900.0,
            "creator_allowed_countries": ["IN", "GLOBAL"],
            "audience_allowed_countries": ["GLOBAL"],
            "footage_rules": "Only official VODs.",
            "editing_rules": "",
            "eligibility_requirements": "",
        },
    ).json()

    opp_gaming = client.get("/api/campaigns/opportunities?content_category=gaming").json()
    assert any(o["id"] == c_resp["id"] for o in opp_gaming)
    opp_podcast = client.get("/api/campaigns/opportunities?content_category=podcast").json()
    assert all(o["id"] != c_resp["id"] for o in opp_podcast)

    src_resp = client.post(
        "/api/sources/ingest-local",
        json={
            "file_path": str(src_mp4),
            "permission_verified": True,
            "rights_holder": "Self Test",
            "license_reference": "fixture",
            "allowed_campaign_ids": [c_resp["id"]],
        },
    ).json()["source"]

    clip_1 = client.post(
        "/api/clips",
        json={
            "source_id": src_resp["id"],
            "campaign_id": c_resp["id"],
            "template_id": tpl_names["Gaming VOD Split"]["id"],
            "title": "Gaming Clutch Split",
            "trim_start_sec": 0.5,
            "trim_end_sec": 4.5,
            "hook_text": "INSANE CLUTCH MOMENT",
            "hook_style": "animated_headline",
            "hook_duration_sec": 2.2,
            "auto_render": False,
        },
    ).json()

    clip_2 = client.post(
        "/api/clips",
        json={
            "source_id": src_resp["id"],
            "campaign_id": c_resp["id"],
            "template_id": tpl_names["Modern Podcast"]["id"],
            "title": "Second Style Clip",
            "trim_start_sec": 0.5,
            "trim_end_sec": 4.5,
            "auto_render": False,
        },
    ).json()

    # Instant JPEG frame preview without rendering full MP4
    pv = client.post(
        f"/api/clips/{clip_1['id']}/preview-frame",
        json={
            "subtitle_style": "vintage_film",
            "hook_text": "WATCH UNTIL END",
            "hook_style": "title_card",
            "time_sec": 0.6,
            "preview_text": "YOU HAVE TO trust yourself.",
            "effects": {"film_grain_style": "16mm", "film_grain_intensity": 0.35},
        },
    )
    assert pv.status_code == 200
    assert pv.headers["content-type"].startswith("image/jpeg")
    assert len(pv.content) > 5000

    # Batch preset apply across clips
    batch_res = client.post(
        "/api/clips/batch",
        json={
            "clip_ids": [clip_1["id"], clip_2["id"]],
            "action": "apply_template",
            "template_id": tpl_names["Gaming VOD Split"]["id"],
        },
    ).json()
    assert batch_res["succeeded"] == 2
    assert client.get(f"/api/clips/{clip_2['id']}").json()["template_id"] == tpl_names["Gaming VOD Split"]["id"]

    # Synchronous draft render via API with Gaming split + Opening Hook + Vintage Film effects
    r_res = client.post(f"/api/clips/{clip_1['id']}/render?async_job=false&quality=draft")
    assert r_res.status_code == 200
    r_out = r_res.json()
    assert Path(r_out["output_video_path"]).exists()
    assert r_out["width"] == 540 and r_out["height"] == 960
    assert r_out["layout_used"] in {"gaming_facecam_split", "single_speaker"}


def test_style_preview_respects_silence_hook_window_and_campaign(container, sample_video_path):
    import cv2
    import numpy as np

    source = container.ingestion.ingest_local_file(sample_video_path)["source"]
    clip = container.editor.create_clip_from_moment(source_id=source["id"])
    preview = container.editor.render_preview_frame
    options = {"time_offset_sec": 3, "hook_duration_sec": 1, "hook_style": "title_card"}
    baseline = preview(clip["id"], hook_text="", **options)
    assert preview(clip["id"], hook_text="Expired hook", **options) == baseline
    assert preview(clip["id"], preview_text="Explicit sample", **options) != baseline

    # Without speech the flat-color fixture should have no rendered caption glyphs.
    frame = cv2.imdecode(np.frombuffer(baseline, np.uint8), cv2.IMREAD_COLOR)
    assert frame[500:800].std(axis=(0, 1)).max() < 2

    campaign = container.campaigns.create_campaign({"title": "Plain footage", "overlay_logo_allowed": False})
    restricted = container.editor.create_clip_from_moment(source_id=source["id"], campaign_id=campaign["id"])
    options["time_offset_sec"] = .5
    assert preview(restricted["id"], hook_text="Blocked hook", **options) == preview(
        restricted["id"], hook_text="", **options
    )


def test_preview_seeks_in_edited_time_after_silence_cut(container, sample_video_path):
    import cv2
    import numpy as np
    from clipflow.db.models import TranscriptSegment

    sid = container.ingestion.ingest_local_file(sample_video_path)["source"]["id"]
    container.ingestion.ensure_audio_cached(sid)
    words = [{"word": "first", "start": .2, "end": 1.4},
             {"word": "second", "start": 3.3, "end": 4.5}]
    with container.db.session() as db:
        db.add(TranscriptSegment(source_id=sid, segment_index=0, start_sec=.2, end_sec=4.5,
                                 text="first second", words_json=json.dumps(words)))
    clip = container.editor.create_clip_from_moment(source_id=sid)
    preview = container.editor.render_preview_frame
    def pixel():
        jpg = preview(clip["id"], time_offset_sec=2.9)
        return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)[320, 220]
    # Scene cut is at source time 3.5. Removing the silent gap moves it ahead of 2.9.
    blue, _, red = pixel()
    assert red > blue
    container.review.update_clip(clip["id"], {"remove_silence": False})
    blue, _, red = pixel()
    assert blue > red
