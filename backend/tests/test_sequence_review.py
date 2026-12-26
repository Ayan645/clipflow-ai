from pathlib import Path
import shutil
import subprocess
import wave

import numpy as np
import pytest

from clipflow.config import Settings
from clipflow.core.sequence_review import FoleyReference, ProtectedHold, inspect_foley, inspect_mono
from clipflow.core.sound_design import SoundDesignConfig, plan_sfx_events, sfx_delay_value
from clipflow.services.qc import ClipsQCService


def test_sequence_review_finds_static_middle_and_honors_editorial_hold(tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required to render the control")
    video = tmp_path / "sequence.mp4"
    subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc2=s=144x256:r=24:d=5", "-filter_complex",
         "[0:v]split[a][b];[a][b]freezeframes=first=34:last=91:replace=33",
         "-c:v", "mpeg4", str(video)],
        check=True,
    )
    service = ClipsQCService(None, Settings(data_dir=tmp_path, allow_paid_gemini=False, _env_file=None))
    default = service.inspect_rendered_sequence(video)
    assert "sequence_motion" not in default["metrics"]

    flags = service.inspect_rendered_sequence(video, playback_review=True)
    motion = flags["metrics"]["sequence_motion"]
    assert motion["frames_traversed"] == 120
    assert motion["motion_windows"][-1]["time_sec"] > 4.8
    assert any(code["code"] == "low_motion_review" for code in flags["issues"])
    assert flags["remediation_suggestions"] == []
    low, high = motion["low_motion_for_review"][0]
    # A three-frame sample history compares pictures two sample intervals apart.
    # Allow the first complete comparison inside the freeze to land one interval later.
    latency = 3 * motion["sample_interval_sec"] + .001
    assert 34 / 24 <= low <= 34 / 24 + latency
    assert 92 / 24 - latency <= high <= 92 / 24 + latency

    protected = service.inspect_rendered_sequence(
        video, playback_review=True, protected_holds=(ProtectedHold(1.3, 4.0, "Let the reaction play."),)
    )
    assert protected["metrics"]["sequence_motion"]["low_motion_for_review"] == []
    assert protected["metrics"]["mobile_mono"]["status"] == "unavailable"


def test_known_foley_is_matched_in_stereo_and_duplicate_is_flagged():
    sr = 16000
    cue = np.zeros((2400, 2), np.float32)
    rng = np.random.default_rng(27)
    cue[102:1400] = rng.normal(0, .06, (1298, 1)) * [1, .8]
    contact = 1.25
    reference = FoleyReference(contact, cue)
    audio = rng.normal(0, .001, (sr * 3, 2))
    start = round(contact * sr) - 102
    audio[start:start + len(cue)] += cue
    single = inspect_foley(audio, reference, 24)
    assert single["within_frame"]
    assert not single["duplicate"]
    assert abs(single["attacks"][0]["offset_ms"]) <= 1

    later = start + sr // 8
    audio[later:later + len(cue)] += .4 * cue
    doubled = inspect_foley(audio, reference, 24)
    assert doubled["duplicate"]
    assert abs(doubled["attacks"][1]["offset_ms"] - 125) <= 1
    assert inspect_foley(np.roll(audio, sr // 12, axis=0), reference, 24)["within_frame"] is False


def test_mobile_mono_detects_sustained_anti_phase_but_quiet_and_panned_audio_are_safe():
    t = np.arange(16000) / 16000
    tone = .15 * np.sin(2 * np.pi * 770 * t)
    right = tone.copy()
    right[4000:8000] *= -1
    result = inspect_mono(np.column_stack((tone, right)))
    assert len(result["risky_windows"]) == 1
    risk = result["risky_windows"][0]
    assert (risk["start_sec"], risk["end_sec"]) == (.25, .5)
    assert risk["worst_loss_db"] < -20
    assert not inspect_mono(np.column_stack((tone, np.zeros_like(tone))))["risky_windows"]
    assert inspect_mono(np.column_stack((tone, -tone)) * 1e-4)["status"] == "quiet"


def test_verified_sfx_path_compensates_for_attack_preroll(tmp_path: Path):
    pcm = np.zeros((1600, 2), dtype="<i2")
    pcm[320:480] = -32768
    wave_path = tmp_path / "cue.wav"
    with wave.open(str(wave_path), "wb") as audio:
        audio.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        audio.writeframes(pcm.tobytes())
    data = {"sound_design_enabled": True, "structural_sfx_only": True, "structural_sfx_events": [
        {"t": 1.125, "name": "impact", "gain_db": -20, "verified_contact": True},
        {"t": 1.5, "name": "impact", "gain_db": -20},
    ]}
    cfg = SoundDesignConfig.from_dict(data)
    verified, legacy = plan_sfx_events(duration_sec=3, cut_times=[], beat_times=[], has_hook=False, cfg=cfg)
    assert sfx_delay_value(wave_path, verified) == "53680S"
    assert sfx_delay_value(wave_path, legacy) == "1500"


def test_mono_risk_spans_fft_batches_and_ends_at_last_sample(monkeypatch):
    sr = 16000
    t = np.arange(8 * sr + 960) / sr
    tone = .15 * np.sin(2 * np.pi * 770 * t)
    right = tone.copy()
    right[t >= 3.875] *= -1
    real_fft = np.fft.rfft
    batches = []

    def record_batch(samples, **kwargs):
        batches.append(len(samples))
        return real_fft(samples, **kwargs)

    monkeypatch.setattr(np.fft, "rfft", record_batch)
    report = inspect_mono(np.column_stack((tone, right)))
    assert max(batches) <= 32
    risk, = report["risky_windows"]
    assert risk["start_sec"] == 3.875
    assert risk["end_sec"] == len(tone) / sr
    assert risk["worst_loss_db"] < -30


@pytest.mark.parametrize("structural_only", [False, True])
def test_duplicate_paths_keep_one_verified_hit_and_distinct_layers(structural_only):
    events = [
        {"t": .125, "name": "shutter", "gain_db": -18},
        {"t": .1251, "name": "shutter", "gain_db": -23, "verified_contact": True},
        {"t": .125, "name": "sub_hit", "gain_db": -25},
        {"t": .35, "name": "shutter", "gain_db": -24},
    ]
    cfg = SoundDesignConfig(sound_design_enabled=True, structural_sfx_events=events,
                            structural_sfx_only=structural_only)
    plan = plan_sfx_events(duration_sec=5, cut_times=[], beat_times=[], has_hook=True, cfg=cfg)
    assert plan == [events[2], events[1], events[3]]
    assert len(cfg.structural_sfx_events) == 4
