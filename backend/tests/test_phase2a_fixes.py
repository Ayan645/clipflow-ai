from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import subprocess
import wave

import numpy as np
import pytest

from clipflow.config import Settings
from clipflow.core.hardware import detect_hardware
from clipflow.db.models import ApiUsageLog, SourceMedia, TranscriptSegment
from clipflow.services.editor import (
    PLATFORM_SAFE_ZONES,
    _render_subtitle_strip,
    _render_top_overlay_strip,
    get_platform_safe_zone,
    interpolate_crop_center,
)
from clipflow.services.ingestion import compute_file_sha256, probe_media
from clipflow.services.moments import chunk_transcript_windows, deduplicate_candidates
from clipflow.services.transcription import select_whisper_model


def test_india_creator_default_and_separated_geo_filtering(client, tmp_path: Path):
    default_settings = Settings(data_dir=tmp_path / "defaults")
    assert default_settings.creator_country == "IN"
    assert default_settings.effective_creator_country() == "IN"
    assert default_settings.audience_country == "GLOBAL"

    status = client.get("/api/system/status").json()
    # Set runtime creator to India and audience to US
    upd = client.put(
        "/api/system/settings",
        json={"creator_country": "IN", "audience_country": "US"},
    )
    assert upd.status_code == 200
    assert upd.json()["creator_country"] == "IN"
    assert upd.json()["audience_country"] == "US"
    assert "user_country" in status["settings"]

    # 1. Campaign explicitly allowing Indian creators targeting US audience -> eligible
    c_in_ok = client.post(
        "/api/campaigns",
        json={
            "title": "IN Creator -> US Audience",
            "cpm_usd": 3.0,
            "total_budget_usd": 1000.0,
            "creator_allowed_countries": ["IN", "US"],
            "audience_allowed_countries": ["US", "GB"],
        },
    ).json()
    assert c_in_ok["eligible_for_user"] is True
    assert c_in_ok["creator_geo_restricted"] is False
    assert c_in_ok["audience_geo_restricted"] is False

    # 2. Campaign blocking India creators even if targeting US audience -> creator_geo_restricted
    c_in_blocked = client.post(
        "/api/campaigns",
        json={
            "title": "US Creators Only -> US Audience",
            "cpm_usd": 4.0,
            "total_budget_usd": 1000.0,
            "creator_allowed_countries": ["US"],
            "creator_restricted_countries": ["IN"],
            "audience_allowed_countries": ["US"],
        },
    ).json()
    assert c_in_blocked["eligible_for_user"] is False
    assert c_in_blocked["creator_geo_restricted"] is True
    assert "creator_geo_restricted" in c_in_blocked["flags"]

    # 3. Campaign allowing India creators, but disallowing CA audience when settings target CA
    client.put("/api/system/settings", json={"audience_country": "CA"})
    c_aud_blocked = client.post(
        "/api/campaigns",
        json={
            "title": "IN Creator -> US Only Audience",
            "cpm_usd": 5.0,
            "total_budget_usd": 1000.0,
            "creator_allowed_countries": ["GLOBAL"],
            "audience_allowed_countries": ["US"],
        },
    ).json()
    assert c_aud_blocked["eligible_for_user"] is False
    assert c_aud_blocked["audience_geo_restricted"] is True
    assert "audience_geo_restricted" in c_aud_blocked["flags"]


def test_long_transcript_windowing_and_daily_api_spend_cap(container, sample_video_path: Path):
    # Create a >55,000 character transcript (exceeding the old 48k truncation limit)
    segments: list[TranscriptSegment] = []
    t = 0.0
    total_chars = 0
    filler = "Today we discuss standard production workflows and operational updates in studio setups. "
    for idx in range(520):
        # Put an ultra-high-signal moment near the very end (~28 minutes / >50k chars)
        if idx == 500:
            text = "How did an Indian creator make 450% growth and 120000 rupees profit in 14 days? Here is the exact mistake nobody talks about!"
        elif idx == 501:
            text = "Seriously, 92% of beginners lose their secret advantage because of this shocking myth, so wait until the final proof."
        else:
            text = f"Segment {idx}: {filler}"
        total_chars += len(text)
        segments.append(
            TranscriptSegment(
                source_id=1,
                segment_index=idx,
                start_sec=round(t, 2),
                end_sec=round(t + 3.2, 2),
                text=text,
                words_json="[]",
            )
        )
        t += 3.3

    assert total_chars > 52000
    windows = chunk_transcript_windows(segments, max_chars=12000, overlap_sec=30.0)
    assert len(windows) >= 5
    # Verify late transcript reaches the final window AND overlap preserves continuity
    assert float(windows[-1][-1].end_sec) == float(segments[-1].end_sec)
    assert float(windows[1][0].start_sec) <= float(windows[0][-1].end_sec)

    # Full-video heuristic scan must discover the late moment past 1600s (>48k chars)
    candidates = container.moments._analyze_local_heuristic(
        segments,
        energy_bins=[],
        scene_cuts=[],
        campaign=None,
        min_dur=6,
        max_dur=25,
        max_candidates=6,
    )
    assert any(float(c["start_sec"]) >= 1600.0 for c in candidates)

    # Global deduplication keeps highest ranked non-overlapping interval
    deduped = deduplicate_candidates(
        [
            {"start_sec": 100.0, "end_sec": 130.0, "standalone_score": 60, "retention_score": 60, "campaign_relevance_score": 60},
            {"start_sec": 105.0, "end_sec": 135.0, "standalone_score": 95, "retention_score": 95, "campaign_relevance_score": 90},
            {"start_sec": 300.0, "end_sec": 330.0, "standalone_score": 80, "retention_score": 80, "campaign_relevance_score": 80},
        ],
        max_candidates=4,
    )
    assert len(deduped) == 2
    assert deduped[0]["start_sec"] == 105.0

    # Daily API spend limit enforcement: seed spend above cap and verify Gemini calls are halted cleanly
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="Why 80% of founders miss this profit secret!",
                words_json=json.dumps([
                    {"word": "Why", "start": 0.1, "end": 0.5},
                    {"word": "80%", "start": 0.5, "end": 1.0},
                    {"word": "of", "start": 1.0, "end": 1.4},
                    {"word": "founders", "start": 1.4, "end": 2.2},
                    {"word": "miss", "start": 2.2, "end": 2.8},
                    {"word": "this", "start": 2.8, "end": 3.4},
                    {"word": "secret!", "start": 3.4, "end": 4.0},
                ]),
            )
        )
        session.add(
            ApiUsageLog(
                provider="gemini",
                model="gemini-2.5-flash",
                operation="detect_moments_window",
                source_id=src_id,
                input_tokens=100000,
                output_tokens=10000,
                estimated_cost_usd=container.settings.daily_api_spend_limit_usd + 0.5,
                cached=False,
            )
        )
    container.secrets.set_secret("gemini_api_key", "AIza-fake-cap-test-key")
    import google.genai as genai

    called = False

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.models = self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def generate_content(self, *args, **kwargs):
            nonlocal called
            called = True
            raise AssertionError("Paid Gemini API must not be called when daily spend cap is exceeded")

    container.settings.allow_paid_gemini = True
    res_cap_monkey = container.moments
    original_client = genai.Client
    genai.Client = FakeClient
    try:
        res = res_cap_monkey.detect_moments(src_id, max_candidates=3, use_gemini=True)
    finally:
        genai.Client = original_client
        container.settings.allow_paid_gemini = False
    assert called is False
    assert res["analysis_method"] == "local_heuristic"


def test_hardware_encoder_probe_fallback_on_failure(monkeypatch):
    import clipflow.core.hardware as hw

    hw.detect_hardware.cache_clear()
    monkeypatch.setattr(hw.shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None)
    monkeypatch.setattr(
        hw.subprocess,
        "check_output",
        lambda cmd, **kw: "V....D h264_videotoolbox\nV....D h264_nvenc\nV....D libx264\n"
        if "-encoders" in cmd
        else "",
    )

    def fake_probe(ffmpeg_path: str, encoder: str):
        if encoder == "h264_videotoolbox":
            return False, "vtInitialize failed: unsupported hardware"
        if encoder in {"h264_nvenc", "libx264"}:
            return True, None
        return False, "unknown"

    monkeypatch.setattr(hw, "_probe_encoder_usable", fake_probe)
    monkeypatch.setattr(hw.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hw.platform, "machine", lambda: "arm64")

    caps = detect_hardware(preferred_profile="auto")
    # On Darwin when VideoToolbox probe fails, falls back safely to verified libx264 (never broken VT)
    assert caps.has_videotoolbox is False
    assert caps.video_encoder == "libx264"
    assert caps.active_profile == "cpu"
    assert "h264_videotoolbox" in caps.encoder_probe_errors
    assert "libx264" in caps.verified_encoders

    # On Linux/Windows when NVENC works -> selects h264_nvenc; when NVENC probe fails -> falls back to libx264
    hw.detect_hardware.cache_clear()
    monkeypatch.setattr(hw.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hw.platform, "machine", lambda: "x86_64")
    caps_nv = detect_hardware(preferred_profile="auto")
    assert caps_nv.video_encoder == "h264_nvenc"

    hw.detect_hardware.cache_clear()
    monkeypatch.setattr(
        hw,
        "_probe_encoder_usable",
        lambda ff, enc: (enc == "libx264", None if enc == "libx264" else "nvenc init failed"),
    )
    caps_cpu = detect_hardware(preferred_profile="auto")
    assert caps_cpu.video_encoder == "libx264"
    assert caps_cpu.verified_encoders == ["libx264"]
    assert "h264_nvenc" in caps_cpu.encoder_probe_errors
    hw.detect_hardware.cache_clear()


def test_crop_interpolation_smooth_and_cut_snap():
    samples = [0.2, 0.8]
    dt = 1.0

    # Inside a continuous shot (no scene cuts): smooth monotonic interpolation
    v_25 = interpolate_crop_center(samples, dt, 0.25, cut_out_times=[])
    v_50 = interpolate_crop_center(samples, dt, 0.50, cut_out_times=[])
    v_75 = interpolate_crop_center(samples, dt, 0.75, cut_out_times=[])
    assert 0.2 < v_25 < v_50 < v_75 < 0.8
    assert math.isclose(v_50, 0.5, abs_tol=1e-4)

    # Across a scene cut at t=0.5s: snap instead of panning mid-frame
    assert interpolate_crop_center(samples, dt, 0.45, cut_out_times=[0.5]) == 0.2
    assert interpolate_crop_center(samples, dt, 0.50, cut_out_times=[0.5]) == 0.8


def test_multilingual_hindi_hinglish_model_and_devanagari_render(container, sample_video_path: Path):
    s = Settings()
    # Auto/Hindi/Hinglish must choose multilingual model (not .en)
    m_auto, l_auto, p_auto = select_whisper_model(s, "mlx_whisper", language_hint="auto")
    assert ".en" not in m_auto
    assert l_auto is None

    m_hi, l_hi, p_hi = select_whisper_model(s, "mlx_whisper", language_hint="hi")
    assert ".en" not in m_hi
    assert l_hi == "hi"

    m_hg, l_hg, p_hg = select_whisper_model(s, "mlx_whisper", language_hint="hinglish")
    assert ".en" not in m_hg
    assert l_hg is None
    assert p_hg is not None and "Hinglish" in p_hg

    # Explicit English can safely pick .en
    m_en, l_en, _ = select_whisper_model(s, "mlx_whisper", language_hint="en")
    assert ".en" in m_en
    assert l_en == "en"

    # Verify Devanagari caption strip renders real opaque glyph pixels
    overlay = _render_subtitle_strip(
        1080,
        280,
        [{"word": "नमस्ते"}, {"word": "इंडिया"}],
        0,
        "karaoke_pill",
        58,
        "#FFFFFF",
        "#FACC15",
        safe_zone=get_platform_safe_zone("youtube_shorts"),
    )
    _, _, fg_premul, inv_alpha = overlay
    assert (255 - inv_alpha).max() > 200
    assert fg_premul.max() > 50

    # End-to-end Hindi clip render (ensuring FFmpeg + Devanagari overlay + BT.709 succeed)
    ing = container.ingestion.ingest_local_file(
        sample_video_path, permission_verified=True, language_hint="hi"
    )
    assert ing["source"]["language_hint"] == "hi"
    src_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(src_id)
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="नमस्ते इंडिया आज बड़ी ग्रोथ",
                words_json=json.dumps([
                    {"word": "नमस्ते", "start": 0.1, "end": 0.9},
                    {"word": "इंडिया", "start": 0.9, "end": 1.8},
                    {"word": "आज", "start": 1.8, "end": 2.5},
                    {"word": "बड़ी", "start": 2.5, "end": 3.2},
                    {"word": "ग्रोथ", "start": 3.2, "end": 4.0},
                ]),
            )
        )
    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        title="Hindi Clip",
        trim_start_sec=0.0,
        trim_end_sec=4.2,
    )
    rendered = container.editor.render_clip(clip["id"])
    assert rendered["width"] == 1080
    assert rendered["height"] == 1920


def test_hdr_to_sdr_probe_and_bt709_render(container, tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")

    # Generate a real 10-bit PQ BT.2020 HDR synthetic MP4 clip
    hdr_path = tmp_path / "hdr_pq_sample.mp4"
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", "color=c=#808080:s=1280x720:d=3.5:r=24",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3.5:sample_rate=48000",
        "-vf", "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
        "-pix_fmt", "yuv420p10le",
        "-color_primaries", "bt2020",
        "-color_trc", "smpte2084",
        "-colorspace", "bt2020nc",
        "-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac", "-b:a", "128k",
        str(hdr_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)

    probe_in = probe_media(hdr_path)
    assert probe_in.is_hdr is True
    assert probe_in.color_transfer == "smpte2084"
    assert probe_in.color_primaries == "bt2020"

    ing = container.ingestion.ingest_local_file(hdr_path, permission_verified=True)
    assert ing["source"]["is_hdr"] is True
    src_id = ing["source"]["id"]
    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        title="HDR to SDR Clip",
        trim_start_sec=0.0,
        trim_end_sec=3.2,
    )
    rendered = container.editor.render_clip(clip["id"])
    assert rendered["width"] == 1080
    out_probe = probe_media(Path(rendered["output_video_path"]))
    assert out_probe.is_hdr is False
    assert out_probe.color_space == "bt709"
    assert out_probe.color_transfer == "bt709"
    assert out_probe.color_primaries == "bt709"
    assert out_probe.pix_fmt == "yuv420p"


def test_platform_safe_zones_instagram_reels_and_youtube_shorts():
    for platform in ("instagram_reels", "youtube_shorts"):
        sz = get_platform_safe_zone(platform)
        assert sz.name == platform
        # Top disclosure overlay must clear platform top margin and right rail
        top_ov = _render_top_overlay_strip(
            1080, "Paid Partnership • #ad", "BRAND", "top_left", safe_zone=sz
        )
        assert top_ov is not None
        tx, ty, t_fg, _ = top_ov
        th, tw = t_fg.shape[:2]
        assert ty >= sz.top_px - 2
        assert tx >= sz.left_px - 2
        assert tx + tw <= 1080 - sz.right_px + 2

        # Subtitle overlay must fit safely inside horizontal safe margins (no right-rail button overlap)
        sub_ov = _render_subtitle_strip(
            1080,
            280,
            [{"word": "THIS"}, {"word": "IS"}, {"word": "SAFE"}, {"word": "CAPTION"}, {"word": "WRAPPING"}],
            1,
            "karaoke_pill",
            58,
            "#FFFFFF",
            "#FACC15",
            safe_zone=sz,
        )
        sx, sy, s_fg, _ = sub_ov
        sh, sw = s_fg.shape[:2]
        assert sx >= sz.left_px - 8
        assert sx + sw <= 1080 - sz.right_px + 8
        assert sy + sh <= 280


def test_silence_removal_audio_continuity_and_av_sync(container, tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg/ffprobe required")

    # 6s video: loud 440Hz tone (0..1.5s), digital silence (1.5..3.5s), loud 523Hz tone (3.5..6.0s)
    src_mp4 = tmp_path / "silence_cut_sync.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=#1f2937:s=1280x720:d=6.0:r=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5:sample_rate=48000",
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:d=2.0",
            "-f", "lavfi", "-i", "sine=frequency=523:duration=2.5:sample_rate=48000",
            "-filter_complex", "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]",
            "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )

    ing = container.ingestion.ingest_local_file(src_mp4, permission_verified=True)
    src_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(src_id)
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=5.8,
                text="First part before pause, second part after.",
                words_json=json.dumps([
                    {"word": "First", "start": 0.1, "end": 0.8},
                    {"word": "part", "start": 0.8, "end": 1.4},
                    {"word": "second", "start": 3.6, "end": 4.5},
                    {"word": "part", "start": 4.5, "end": 5.6},
                ]),
            )
        )

    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        title="Silence Removal Sync Test",
        trim_start_sec=0.0,
        trim_end_sec=5.9,
    )
    rendered = container.editor.render_clip(clip["id"])
    out_mp4 = Path(rendered["output_video_path"])
    assert rendered["duration_sec"] < 5.0  # Mid silence trimmed cleanly

    # Probe exact video & audio stream durations for A/V sync
    raw_streams = subprocess.run(
        [ffprobe, "-v", "quiet", "-print_format", "json", "-show_streams", str(out_mp4)],
        check=True,
        capture_output=True,
        text=True,
    )
    streams = json.loads(raw_streams.stdout)["streams"]
    v_dur = float(next(s for s in streams if s["codec_type"] == "video")["duration"])
    a_dur = float(next(s for s in streams if s["codec_type"] == "audio")["duration"])
    assert abs(v_dur - a_dur) < 0.08

    # Decode rendered audio to PCM WAV and ensure micro-fade prevents full-scale click step (>0.85 jump)
    out_wav = tmp_path / "rendered_check.wav"
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(out_mp4), "-ac", "1", "-ar", "48000", str(out_wav)],
        check=True,
        capture_output=True,
    )
    with wave.open(str(out_wav), "rb") as wf:
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    max_step = float(np.max(np.abs(np.diff(pcm))))
    assert max_step < 0.65


def test_compliance_does_not_autopass_unknown_or_unattested_rules(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    src_id = ing["source"]["id"]

    camp = container.campaigns.create_campaign(
        {
            "title": "Opaque Campaign Terms",
            "cpm_usd": 4.0,
            "total_budget_usd": 1000.0,
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "disclosure_required": False,
            "music_policy": "unknown",
            "aspect_ratio": "unknown",
            "unverified_fields": ["remaining_budget_usd", "creator_country_eligibility"],
            "footage_rules": "Only B-roll from folder X is permitted.",
            "editing_rules": "Never speed-ramp host footage over 1.2x.",
        }
    )

    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        campaign_id=camp["id"],
        title="Compliance Unknown Check",
        trim_start_sec=0.0,
        trim_end_sec=4.0,
    )
    container.editor.render_clip(clip["id"])

    val = container.review.validate_compliance(clip["id"])
    assert val["passed"] is False
    error_rules = {c["rule_id"] for c in val["checks"] if c["severity"] == "error"}
    assert "unverified_campaign_terms" in error_rules
    assert "music_policy" in error_rules
    assert "aspect_ratio" in error_rules
    assert "footage_rules" in error_rules
    assert "editing_rules" in error_rules

    # Cannot approve when unknown/unverified rules fail
    with pytest.raises(ValueError, match="failed compliance validation"):
        container.review.approve_clip(clip["id"])

    # Verify/resolve unknown campaign terms first, then attest manual rules
    container.campaigns.update_campaign(
        camp["id"],
        {"music_policy": "original_only", "aspect_ratio": "9:16", "unverified_fields": []},
    )
    # Without attestations on footage_rules / editing_rules, still blocks approval AND flags music/watermark as warning
    val2 = container.review.validate_compliance(clip["id"])
    assert val2["passed"] is False
    warn_rules = {c["rule_id"] for c in val2["checks"] if c["severity"] == "warning"}
    assert "music_policy" in warn_rules
    assert "watermark_policy" in warn_rules

    approved = container.review.approve_clip(
        clip["id"],
        approved_by="qa",
        attestations={
            "footage_rules": True,
            "editing_rules": True,
            "music_policy": True,
            "no_watermarks": True,
        },
    )
    assert approved["review_status"] == "approved"
    assert approved["compliance_status"] == "passed"
