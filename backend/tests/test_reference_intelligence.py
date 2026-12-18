import json
import random
import shutil
import struct
import subprocess
import wave

import pytest

from clipflow.core import reference_intelligence as reference


@pytest.fixture
def detector_output():
    return {
        "measured": {
            "width": 1920, "height": 1080, "audio_rms_db": None, "audio_crest_db": None,
            "mean_luma_255": 90, "mean_saturation_255": 86, "mean_warmth_r_minus_b": 13,
            "mean_tonal_contrast": 48,
        },
        "estimated": {
            "caption_evidence": "no recurring caption evidence", "approximate_words": None,
            "caption_center_y": None, "caption_height": None,
            "motion": [{"from_sec": 1.13, "t": 1.25, "scale_ratio": 1.0},
                       {"from_sec": 1.27, "t": 1.45, "scale_ratio": 1.01}],
            "samples": [
                {"t": 0.5, "ocr_succeeded": False, "lines": []},
                {"t": 1.25, "ocr_succeeded": True,
                 "lines": [{"text": "untrusted reference words", "box": [.3, .4, .5, .6], "words": 3}]},
            ],
        },
        "timeline_inputs": {
            "boundaries_sec": [0.0, 1.25, 2.8],
            "frame_samples": [{"requested_sec": 1.25, "face_boxes_xywh": [[.1, .2, .2, .3]], "luma_255": 100}],
            "audio_block_dbfs_p10_p50_p90": None,
        },
    }


def test_profile_keeps_coverage_provenance_and_interpretation_separate(detector_output):
    profile = reference.build_profile(detector_output, "example")
    first, second = profile["shots"]
    assert [first["duration_sec"], second["duration_sec"]] == [1.25, 1.55]
    assert second["face_detection_samples"][0]["boxes_xywh"] == [[.1, .2, .2, .3]]
    assert [s["t"] for s in second["motion_samples"]] == [1.45]
    assert first["text_region_samples"] == []
    assert second["text_region_samples"][0]["regions"][0]["words"] == 3
    assert "untrusted reference words" not in json.dumps(profile)
    assert profile["card"]["shots_with_samples"]["text_region_samples"] == 1
    assert profile["card"]["audio_dynamics"] is None
    assert profile["music_alignment"]["status"] == "unavailable"
    assert profile["ai_interpretations"] == []


def test_cache_reuses_recovers_and_invalidates(tmp_path, monkeypatch, detector_output):
    video = tmp_path / "reference.mp4"
    video.write_bytes(b"A local test stub.")
    cache = tmp_path / "cache"
    calls = []

    def analyze(*args, **kwargs):
        calls.append(kwargs)
        return detector_output

    monkeypatch.setattr(reference, "analyze_reference_video", analyze)
    initial, state = reference.inspect_reference(video, cache)
    assert state == {"observations_hit": False, "profile_hit": False}
    cached, state = reference.inspect_reference(video, cache)
    assert cached == initial
    assert state == {"observations_hit": True, "profile_hit": True}
    assert len(calls) == 1
    next(cache.glob("observations-*.json")).write_text("{}")
    reference.inspect_reference(video, cache)
    assert len(calls) == 2
    video.write_bytes(b"Changed even though the filename stayed the same.")
    newer, state = reference.inspect_reference(video, cache)
    assert newer["source_sha256"] != initial["source_sha256"]
    assert state == {"observations_hit": False, "profile_hit": False}
    assert len(calls) == 3


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="Requires local FFmpeg")
def test_local_aligned_stem_measures_cut_offset_within_coverage(tmp_path):
    rate = 16_000
    rng = random.Random(3)
    score = tmp_path / "pulses.wav"
    samples = [0] * rate * 2
    for pulse in [0.5, 1.0, 1.5]:
        index = round(pulse * rate)
        samples[index:index + 320] = [rng.randint(-29000, 29000) for _ in range(320)]
    with wave.open(str(score), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    result = reference._score_observation(score, 1.0, 4.0, [0.75, 1.5, 2.5, 3.5], "auto")
    assert result["status"] == "sampled"
    assert result["score_coverage_sec"] == [1.0, 3.0]
    assert [pair["cut_sec"] for pair in result["cut_offsets"]] == [1.5, 2.5]
    assert all(abs(pair["cut_minus_accent_ms"]) < 30 for pair in result["cut_offsets"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="Requires local FFmpeg")
def test_reference_pts_from_silent_actual_render(tmp_path):
    video = tmp_path / "reference.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=black:s=160x96:r=25:d=1", "-f", "lavfi", "-i",
                    "color=c=white:s=160x96:r=25:d=1", "-filter_complex", "concat=n=2:v=1:a=0",
                    "-c:v", "mpeg4", str(video)], check=True)
    profile, _ = reference.inspect_reference(video, tmp_path / "cache", seconds=2)
    assert [shot["start_sec"] for shot in profile["shots"]] == [0.0, 1.0]
    assert profile["card"]["audio_dynamics"] is None
    assert profile["card"]["color_sample_means"]["mean_luma_255"] == pytest.approx(127.5)


def test_videomd_render_marks_inferred_and_hides_raw_ocr(detector_output):
    profile = reference.build_profile(
        detector_output, "sha-demo", flash_events=[{"t_sec": 1.877, "kind": "exposure_flash", "delta_luma": 19.0}]
    )
    md = reference.render_videomd(profile)
    assert md.startswith("---\nformat: videomd\nversion: 1\n")
    assert "```videomd-timeline" in md
    assert "ai_interpretations: 0" in md
    assert "text_boxes~=1" in md
    assert "Flash candidates separated from cuts: 1" in md
    assert "untrusted reference words" not in md
    assert "approx_tokens:" in md
    assert "chars:" in md


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="Requires local FFmpeg")
def test_scan_with_rust_cli_smoke(tmp_path):
    video = tmp_path / "rust_scan_smoke.mp4"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=160x96:r=25:d=1",
            "-f", "lavfi", "-i", "color=c=white:s=160x96:r=25:d=1",
            "-filter_complex", "concat=n=2:v=1:a=0",
            "-c:v", "mpeg4", str(video),
        ],
        check=True,
    )
    report = reference.scan_with_rust_cli(video, seconds=2.0, cache_dir=tmp_path / "cache", output_format="json")
    if report is None:
        pytest.skip("clipflow-scan binary not built")
    assert report["engine"].startswith("clipflow-scan-rs/")
    assert [round(s["start_sec"], 1) for s in report["shots"]] == [0.0, 1.0]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="Requires local FFmpeg")
def test_flash_frame_separated_from_real_cut(tmp_path):
    video = tmp_path / "flash_and_cut.mp4"
    # 0.0-1.0s dark gray, 1.00-1.08s bright white flash, 1.08-2.0s dark gray (same shot), 2.0-3.0s solid blue (real cut)
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x202020:s=160x96:r=25:d=1.00",
            "-f", "lavfi", "-i", "color=c=0xffffff:s=160x96:r=25:d=0.08",
            "-f", "lavfi", "-i", "color=c=0x202020:s=160x96:r=25:d=0.92",
            "-f", "lavfi", "-i", "color=c=0x104090:s=160x96:r=25:d=1.00",
            "-filter_complex", "concat=n=4:v=1:a=0",
            "-c:v", "mpeg4", str(video),
        ],
        check=True,
    )
    bounds, flashes, method = reference._detect_shot_candidates(video, 3.0, [0.0, 1.0, 2.0, 3.0])
    assert any(abs(f["t_sec"] - 1.0) <= 0.12 for f in flashes)
    assert any(abs(b - 2.0) <= 0.12 for b in bounds[1:-1])
    assert all(abs(b - 1.0) > 0.12 for b in bounds[1:-1])
    assert "PySceneDetect" in method or "FFmpeg" in method
