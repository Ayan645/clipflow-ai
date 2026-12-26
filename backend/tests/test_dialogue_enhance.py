"""Targeted tests for optional dialogue enhancement backends (production default remains raw)."""

from pathlib import Path
import shutil
import wave

import numpy as np
import pytest

from clipflow.core.dialogue_enhance import _blend_wet_dry, audio_metrics, enhance_dialogue_audio


def _make_noisy_wav(path: Path, sr: int = 16000, dur_sec: float = 2.0) -> None:
    rng = np.random.default_rng(1)
    t = np.arange(int(sr * dur_sec), dtype=np.float32) / sr
    speech = 0.25 * np.sin(2.0 * np.pi * 420.0 * t) * (t > 0.5).astype(np.float32)
    noise = rng.normal(0.0, 0.03, size=len(t)).astype(np.float32)
    pcm = np.round(np.clip(speech + noise, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_raw_preserves_original_and_afftdn_reduces_noise_floor(tmp_path: Path):
    src = tmp_path / "noisy.wav"
    raw_out = tmp_path / "raw.wav"
    _make_noisy_wav(src)
    r_raw = enhance_dialogue_audio(src, raw_out, backend="raw")
    assert r_raw["applied"] is False
    assert src.read_bytes() == raw_out.read_bytes()
    assert audio_metrics(raw_out)["duration_sec"] == pytest.approx(2.0, abs=0.01)

    if shutil.which("ffmpeg"):
        aff_out = tmp_path / "afftdn.wav"
        r_aff = enhance_dialogue_audio(src, aff_out, backend="ffmpeg_afftdn", afftdn_nr=12.0)
        assert r_aff["applied"] is True
        m_raw = audio_metrics(raw_out)
        m_aff = audio_metrics(aff_out)
        assert abs(m_aff["duration_sec"] - m_raw["duration_sec"]) < 0.05
        assert m_aff["noise_floor_p10_dbfs"] <= m_raw["noise_floor_p10_dbfs"] + 0.5

        mix_out = tmp_path / "afftdn_wet50.wav"
        r_mix = enhance_dialogue_audio(src, mix_out, backend="ffmpeg_afftdn", afftdn_nr=12.0, wet=0.5)
        assert r_mix["wet"] == pytest.approx(0.5)
        m_mix = audio_metrics(mix_out)
        assert abs(m_mix["duration_sec"] - m_raw["duration_sec"]) < 0.05
        # Verify exact linear wet/dry blend formula separately (IIR highpass can shift phase on noise).
        a = np.array([0.0, 1.0, -1.0], dtype=np.float32)
        b = np.array([1.0, 0.0, 1.0], dtype=np.float32)
        assert np.allclose(_blend_wet_dry(a, b, 0.25), np.array([0.25, 0.75, -0.5], dtype=np.float32))


def test_dpdfnet_fails_gracefully_when_missing_model_or_runtime(tmp_path: Path):
    src = tmp_path / "noisy.wav"
    _make_noisy_wav(src)
    with pytest.raises((RuntimeError, FileNotFoundError)):
        enhance_dialogue_audio(src, tmp_path / "out.wav", backend="dpdfnet", onnx_model_path=tmp_path / "missing.onnx")
    with pytest.raises(ValueError):
        enhance_dialogue_audio(src, tmp_path / "bad_wet.wav", backend="raw", wet=1.5)
