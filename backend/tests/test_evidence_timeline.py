from collections import Counter
import json
import shutil
import subprocess

import numpy as np
import pytest

from clipflow.services import evidence
from clipflow.services.evidence import AnalysisProfile, DecodeError, EvidenceService
from clipflow.services.moments import detect_scenes_cached


@pytest.fixture
def ffmpeg():
    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("FFmpeg unavailable")
    return binary


def _ffmpeg(binary, *args):
    subprocess.run([binary, "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def test_vfr_cut_uses_presentation_timestamp_and_moments_reuses_it(tmp_path, ffmpeg, monkeypatch):
    source = tmp_path / "vfr.mp4"
    _ffmpeg(ffmpeg,
            "-f", "lavfi", "-i", "color=red:s=320x180:r=24:d=1",
            "-f", "lavfi", "-i", "color=blue:s=320x180:r=24:d=1",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,settb=1/1000,"
            "setpts='if(lt(N,24),N*80,1920+(N-24)*40)'",
            "-fps_mode", "vfr", "-enc_time_base", "1/1000", "-c:v", "libx264", source)

    service = EvidenceService(tmp_path / "evidence")
    result = service.ensure(source)
    assert result.layers["scenes"].sample_count == 48
    assert [cut.start_sec for cut in result.layers["scenes"].events] == pytest.approx([1.92])
    assert result.events_in("scenes", 1.92, 2.0)
    assert result.events_in("scenes", 0, 1.92) == []
    assert result.has_audio is False
    assert result.layers["speech_activity"].status == "unavailable"
    assert result.layers["speech_activity"].reason == "No audio stream"
    assert result.layers["protected_regions"].status == "unavailable"
    assert result.layers["black_frames"].status == "complete"
    assert result.layers["black_frames"].events == []

    def unexpected_decode(*args):
        pytest.fail("Cache hit unexpectedly decoded the video")

    monkeypatch.setattr(evidence, "_proxy_frames", unexpected_decode)
    legacy_path = tmp_path / "scenes" / "source.scenes.json"
    assert detect_scenes_cached(source, legacy_path) == [1.92]
    assert json.loads(legacy_path.read_text()) == [1.92]


def test_evidence_cache_reuse_determinism_and_invalidation(tmp_path, sample_video_path, monkeypatch):
    source = tmp_path / "source.mp4"
    shutil.copyfile(sample_video_path, source)
    service = EvidenceService(tmp_path / "evidence")
    original = evidence._analyze
    calls = Counter()

    def count(source_path, profile, key):
        calls[key] += 1
        return original(source_path, profile, key)

    monkeypatch.setattr(evidence, "_analyze", count)
    result = service.ensure(source)
    assert service.ensure(source) == result
    assert calls[result.cache_key] == 1
    path = service.cache_path(source)
    path.write_text('{"timeline":', encoding="utf-8")
    assert service.get(source) is None
    assert service.ensure(source) == result
    path.write_text(json.dumps({"timeline": "{}", "sha256": "wrong"}))
    assert service.get(source) is None
    assert service.ensure(source) == result
    assert calls[result.cache_key] == 3
    alternate = service.ensure(source, AnalysisProfile(scene_threshold=35))
    assert alternate.cache_key != result.cache_key
    with monkeypatch.context() as versions:
        versions.setattr(evidence, "ANALYZER_VERSION", "next")
        assert service.cache_path(source).stem != result.cache_key
        assert service.get(source) is None
    # Replacing a file with identical bytes still conservatively invalidates stat-based identity.
    replacement = tmp_path / "replacement.mp4"
    shutil.copyfile(source, replacement)
    replacement.replace(source)
    assert service.get(source) is None


def test_partial_decode_preserves_observations_without_cache_and_falls_back(
    tmp_path, sample_video_path, monkeypatch,
):
    def broken_stream(*args):
        for index in range(3):
            yield index, index / 4, 0.25, np.zeros((128, 128, 3), dtype=np.uint8)
        raise DecodeError("test interruption")

    monkeypatch.setattr(evidence, "_proxy_frames", broken_stream)
    service = EvidenceService(tmp_path / "evidence")
    result = service.ensure(sample_video_path)
    assert result.layers["scenes"].status == "partial"
    black = result.layers["black_frames"]
    assert black.status == "partial"
    assert [(event.start_sec, event.end_sec) for event in black.events] == [(0.0, 0.5)]
    assert service.get(sample_video_path) is None
    legacy_path = tmp_path / "scenes" / "fixture.scenes.json"
    assert detect_scenes_cached(sample_video_path, legacy_path) == pytest.approx([3.5], abs=0.04)


def test_letterbox_and_black_are_distinct_and_rotated_geometry_is_used(tmp_path, ffmpeg):
    media = tmp_path / "letterboxed.mp4"
    _ffmpeg(ffmpeg,
            "-f", "lavfi", "-i", "testsrc2=s=320x120:r=10:d=2,pad=320:180:0:30",
            "-f", "lavfi", "-i", "color=black:s=320x180:r=10:d=0.4",
            "-f", "lavfi", "-i", "testsrc2=s=320x120:r=10:d=2,pad=320:180:0:30",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0", "-c:v", "libx264", media)
    service = EvidenceService(tmp_path / "evidence")
    profile = AnalysisProfile(detect_faces=False)
    result = service.ensure(media, profile)
    black = result.layers["black_frames"].events
    assert len(black) == 1
    assert (black[0].start_sec, black[0].end_sec) == pytest.approx((2.0, 2.4))
    band, = result.layers["letterbox"].events
    assert band.region.y == pytest.approx(1 / 6, abs=0.02)
    assert band.region.height == pytest.approx(2 / 3, abs=0.02)

    rotated = tmp_path / "rotated.mp4"
    _ffmpeg(ffmpeg, "-display_rotation:v:0", "90", "-i", media, "-c", "copy", rotated)
    result = service.ensure(rotated, profile)
    assert result.display_size == (180, 320)
    assert result.layers["letterbox"].sample_count > 0
    assert result.layers["letterbox"].events == []  # Rotation changed horizontal bars to vertical bars.
    assert result.layers["black_frames"].events == black
