"""Verify optional Rust `clipflow_native` acceleration matches Python fallbacks."""

from pathlib import Path
import wave

import numpy as np
import pytest

from clipflow.core.effects import ParsedCubeLut, apply_cube_lut_bgr
from clipflow.core.native import get_native
from clipflow.core.sound_design import SAMPLE_RATE, SUPPORTED_SFX, ensure_sfx_wav


def _sample_3d_lut(size: int = 17) -> ParsedCubeLut:
    grid = np.linspace(0.0, 1.0, size, dtype=np.float32)
    r, g, b = np.meshgrid(grid, grid, grid, indexing="ij")
    # Mild warm S-curve style non-identity 3D LUT
    lut_r = np.clip(r ** 0.92 + 0.03, 0.0, 1.0)
    lut_g = np.clip(g ** 0.98, 0.0, 1.0)
    lut_b = np.clip(b ** 1.08, 0.0, 1.0)
    table = np.stack([lut_r, lut_g, lut_b], axis=-1).astype(np.float32)
    return ParsedCubeLut(
        title="warm_test",
        size=size,
        is_3d=True,
        table=table,
        domain_min=(0.0, 0.0, 0.0),
        domain_max=(1.0, 1.0, 1.0),
    )


def test_rust_native_loads():
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built in this environment")
    assert isinstance(native.version(), str) and len(native.version()) > 0


def test_rust_3d_lut_matches_numpy_within_rounding(monkeypatch):
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built")
    rng = np.random.default_rng(7)
    frame = rng.integers(0, 256, size=(120, 90, 3), dtype=np.uint8)
    lut = _sample_3d_lut(17)

    rust_out = apply_cube_lut_bgr(frame, lut, strength=0.65)
    monkeypatch.setattr("clipflow.core.native.get_native", lambda: None)
    py_out = apply_cube_lut_bgr(frame, lut, strength=0.65)

    diff = np.abs(rust_out.astype(np.int16) - py_out.astype(np.int16))
    assert int(diff.max()) <= 1
    assert float(diff.mean()) < 0.3


def test_rust_fused_fx_and_color_stats():
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built")
    frame = np.full((64, 64, 3), 128, dtype=np.uint8)
    out_bytes = native.apply_fused_frame_fx_bgr(
        frame.tobytes(), 64, 64, None, 0, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], 0.0, 0.8, 5.0, 123,
    )
    out = np.frombuffer(out_bytes, dtype=np.uint8).reshape((64, 64, 3))
    assert int(out[0, 0, 0]) < int(out[32, 32, 0]) - 20

    red = np.zeros((8, 8, 3), dtype=np.uint8)
    red[:, :, 2] = 255
    stats = native.frame_color_stats_bgr(red.tobytes(), 8, 8)
    assert abs(stats["mean_warmth_r_minus_b"] - 255.0) < 0.2
    assert abs(native.frame_absdiff_mean(red.tobytes(), np.zeros_like(red).tobytes()) - 85.0) < 0.1


def test_rust_audio_dynamics_matches_python_math():
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built")
    sr = 8000
    t = np.arange(sr * 2, dtype=np.float64) / sr
    sig = 0.4 * np.sin(2.0 * np.pi * 440.0 * t)
    sig[sr : sr + 1600] = 0.0  # one silent 200 ms block
    pcm = np.round(sig * 32767.0).astype("<i2")

    res = native.audio_dynamics_pcm16(pcm.tobytes(), sr)
    assert res is not None
    pcm_f = pcm.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(pcm_f * pcm_f)))
    peak = float(np.max(np.abs(pcm_f)))
    assert abs(res["rms_dbfs"] - round(float(20.0 * np.log10(rms + 1e-6)), 1)) <= 0.1
    assert abs(res["crest_db"] - round(float(20.0 * np.log10((peak + 1e-6) / (rms + 1e-6))), 1)) <= 0.1
    assert res["pause_ratio"] > 0.05


def test_rust_sfx_wav_synthesis(tmp_path: Path):
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built")
    for name in SUPPORTED_SFX:
        wav_path = ensure_sfx_wav(name, tmp_path)
        assert wav_path.exists()
        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getnchannels() == 2
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == SAMPLE_RATE
            assert wf.getnframes() > 1000
