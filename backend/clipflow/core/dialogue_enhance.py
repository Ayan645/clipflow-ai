"""Optional local neural dialogue-enhancement backend (`raw`, `ffmpeg_afftdn`, `dpdfnet`).

Default stays `"raw"` (never changes production defaults). DPDFNet uses Apache-2.0
`Ceva-IP/DPDFNet` ONNX weights at live Hugging Face path `onnx/baseline.onnx`
(`8.72 MB` FP32; note upstream `hub.py` references a stale `dpdfnet_baseline.onnx` name)
executed locally via `onnxruntime` only when explicitly requested and installed.
Original audio, secondary speakers, and campaign audio rules are always preserved
alongside any enhanced sidecar copy.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any
import wave

import numpy as np


def _read_wav_pcm16(path: Path) -> tuple[np.ndarray, int, int]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sampwidth={sw}")
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch)
    return data, sr, ch


def _write_wav_pcm16(path: Path, data: np.ndarray, sr: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.round(np.clip(data, -1.0, 1.0) * 32767.0).astype("<i2")
    ch = 1 if pcm.ndim == 1 else pcm.shape[1]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _blend_wet_dry(original: np.ndarray, enhanced: np.ndarray, wet: float) -> np.ndarray:
    """Blend enhanced and original signals so users can retain natural ambience or secondary voices."""
    w = float(max(0.0, min(1.0, wet)))
    if w >= 0.999:
        return enhanced
    n = min(len(original), len(enhanced))
    return (w * enhanced[:n] + (1.0 - w) * original[:n]).astype(np.float32)


def enhance_dialogue_audio(
    input_wav: Path,
    output_wav: Path,
    *,
    backend: str = "raw",
    onnx_model_path: Path | None = None,
    afftdn_nr: float = 10.0,
    wet: float = 1.0,
) -> dict[str, Any]:
    """Produce an enhanced copy of `input_wav` without altering the original file."""
    if not (0.0 <= float(wet) <= 1.0):
        raise ValueError(f"wet must be in [0.0, 1.0], got {wet}")
    mode = backend.lower().strip()
    t0 = time.perf_counter()
    if mode == "raw":
        shutil.copyfile(input_wav, output_wav)
        in_data, sr, ch = _read_wav_pcm16(input_wav)
        return {
            "backend": "raw",
            "applied": False,
            "wall_sec": round(time.perf_counter() - t0, 3),
            "sample_rate": sr,
            "channels": ch,
            "duration_sec": round(len(in_data) / max(1, sr), 4),
        }

    if mode == "ffmpeg_afftdn":
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("ffmpeg unavailable")
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                ffmpeg, "-nostdin", "-v", "error", "-y",
                "-i", str(input_wav),
                "-af", f"highpass=f=75,afftdn=nr={afftdn_nr:.1f}:nf=-30:tn=1",
                "-c:a", "pcm_s16le", str(output_wav),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        out_data, sr, ch = _read_wav_pcm16(output_wav)
        if wet < 0.999:
            orig_data, o_sr, _ = _read_wav_pcm16(input_wav)
            if o_sr == sr and orig_data.shape == out_data.shape:
                out_data = _blend_wet_dry(orig_data, out_data, wet)
                _write_wav_pcm16(output_wav, out_data, sr)
        return {
            "backend": "ffmpeg_afftdn",
            "applied": True,
            "wet": round(float(wet), 3),
            "wall_sec": round(time.perf_counter() - t0, 3),
            "sample_rate": sr,
            "channels": ch,
            "duration_sec": round(len(out_data) / max(1, sr), 4),
        }

    if mode == "dpdfnet":
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("onnxruntime is not installed in this environment") from exc
        if onnx_model_path is None or not Path(onnx_model_path).is_file():
            raise FileNotFoundError(f"DPDFNet ONNX model not found: {onnx_model_path}")
        return _run_dpdfnet_onnx(input_wav, output_wav, Path(onnx_model_path), ort, t0, wet=float(wet))

    raise ValueError(f"Unsupported dialogue enhancement backend '{backend}'. Choose raw, ffmpeg_afftdn, or dpdfnet.")


def _run_dpdfnet_onnx(
    input_wav: Path,
    output_wav: Path,
    model_path: Path,
    ort: Any,
    t0: float,
    *,
    wet: float = 1.0,
) -> dict[str, Any]:
    """Run causal streaming `Ceva-IP/DPDFNet` ONNX (`16 kHz` STFT-frame contract) preserving duration."""
    data, sr, ch = _read_wav_pcm16(input_wav)
    mono = data.mean(axis=1) if data.ndim == 2 else data
    if sr != 16000:
        raise ValueError(f"DPDFNet baseline expects 16 kHz PCM input, got {sr} Hz")

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])
    in_names = [i.name for i in sess.get_inputs()]
    out_names = [o.name for o in sess.get_outputs()]

    meta = sess.get_modelmeta().custom_metadata_map or {}
    spec_in = sess.get_inputs()[0]
    spec_shape = spec_in.shape
    state_in = sess.get_inputs()[1] if len(in_names) > 1 else None
    n_fft = int(meta.get("n_fft", (int(spec_shape[-2]) - 1) * 2 if isinstance(spec_shape[-2], int) else 320))
    hop = int(meta.get("hop_length", n_fft // 2))

    # Exact Vorbis analysis/synthesis window matching Ceva-IP/DPDFNet ONNX metadata.
    idx = np.arange(n_fft, dtype=np.float32)
    win = np.sin(0.5 * np.pi * (np.sin(np.pi * (idx + 0.5) / float(n_fft)) ** 2)).astype(np.float32)

    orig_len = len(mono)
    # Warm up causal streaming STFT state with 4 lead hops (40 ms @ 16 kHz) to avoid frame-0 startup spikes.
    lead = hop * 4
    pad_tail = (hop - (orig_len % hop)) % hop
    padded = np.pad(mono, (lead, hop + pad_tail), mode="reflect")
    n_frames = max(0, (len(padded) - n_fft) // hop + 1)

    state = None
    if state_in is not None:
        st_shape = [int(d) if isinstance(d, int) and d > 0 else 1 for d in state_in.shape]
        state = np.zeros(st_shape, dtype=np.float32)
        erb_init = [float(v) for v in meta.get("erb_norm_init", "").split(",") if v.strip()]
        spec_init = [float(v) for v in meta.get("spec_norm_init", "").split(",") if v.strip()]
        init_vec = erb_init + spec_init
        if init_vec and state.ndim == 1 and len(init_vec) <= state.size:
            state[-len(init_vec) :] = np.asarray(init_vec, dtype=np.float32)

    out_buf = np.zeros(len(padded), dtype=np.float32)
    win_acc = np.zeros(len(padded), dtype=np.float32)
    win_sq = win * win

    for i in range(n_frames):
        s0 = i * hop
        frame = padded[s0 : s0 + n_fft] * win
        stft = np.fft.rfft(frame, n=n_fft)
        spec = np.stack([stft.real, stft.imag], axis=-1).astype(np.float32)
        if len(spec_shape) == 4:
            spec_inp = spec[None, None, :, :]
        elif len(spec_shape) == 3:
            spec_inp = spec[None, :, :]
        else:
            spec_inp = spec
        feeds = {in_names[0]: spec_inp}
        if state_in is not None and state is not None:
            feeds[in_names[1]] = state
        outputs = sess.run(out_names, feeds)
        enh_spec = np.squeeze(outputs[0])
        if state_in is not None and len(outputs) > 1:
            state = outputs[1]
        c_spec = enh_spec[..., 0] + 1j * enh_spec[..., 1]
        rec = np.fft.irfft(c_spec, n=n_fft).astype(np.float32) * win
        out_buf[s0 : s0 + n_fft] += rec
        win_acc[s0 : s0 + n_fft] += win_sq

    enh = (out_buf / np.maximum(win_acc, 1e-6))[lead : lead + orig_len]
    mixed = _blend_wet_dry(mono, enh, wet)
    _write_wav_pcm16(output_wav, mixed, sr)
    return {
        "backend": "dpdfnet",
        "applied": True,
        "wet": round(float(wet), 3),
        "model": model_path.name,
        "n_fft": n_fft,
        "hop": hop,
        "wall_sec": round(time.perf_counter() - t0, 3),
        "sample_rate": sr,
        "channels": 1,
        "duration_sec": round(len(mixed) / sr, 4),
    }


def audio_metrics(wav_path: Path) -> dict[str, Any]:
    """Compute objective RMS dBFS, peak dBFS, noise-floor p10 dBFS, crest dB, and duration."""
    data, sr, ch = _read_wav_pcm16(wav_path)
    mono = data.mean(axis=1) if data.ndim == 2 else data
    rms = float(np.sqrt(np.mean(mono * mono)))
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    win = max(1, sr // 10)  # 100 ms blocks
    n_blk = len(mono) // win
    if n_blk > 0:
        blocks = mono[: n_blk * win].reshape(n_blk, win)
        blk_rms = np.sqrt(np.mean(blocks * blocks, axis=1))
        blk_db = 20.0 * np.log10(np.maximum(blk_rms, 1e-6))
        p10, p50, p90 = [round(float(v), 2) for v in np.percentile(blk_db, [10, 50, 90])]
    else:
        p10 = p50 = p90 = -120.0
    return {
        "duration_sec": round(len(mono) / max(1, sr), 4),
        "sample_rate": sr,
        "channels": ch,
        "rms_dbfs": round(float(20.0 * math.log10(max(rms, 1e-6))), 2),
        "peak_dbfs": round(float(20.0 * math.log10(max(peak, 1e-6))), 2),
        "crest_db": round(float(20.0 * math.log10(max(peak, 1e-6) / max(rms, 1e-6))), 2),
        "noise_floor_p10_dbfs": p10,
        "median_p50_dbfs": p50,
        "speech_p90_dbfs": p90,
        "est_snr_db": round(p90 - p10, 2),
    }
