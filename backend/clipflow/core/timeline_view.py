"""On-demand rendered timeline strip + RMS waveform + cut-boundary visualization.

Adapted from browser-use/video-use `timeline_view` design principles cleanly onto
ClipFlow's FFmpeg/OpenCV/Pillow stack with zero external dependencies.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Any
import wave

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from clipflow.core.typography import load_editorial_font


def extract_audio_envelope(
    ffmpeg_path: str,
    video_path: Path,
    start_sec: float,
    end_sec: float,
    *,
    samples: int = 800,
) -> tuple[np.ndarray, float]:
    """Return normalized [0..1] windowed RMS envelope plus raw peak RMS over [start_sec, end_sec]."""
    dur = max(0.05, float(end_sec) - float(start_sec))
    proc = subprocess.run(
        [
            ffmpeg_path,
            "-nostdin",
            "-v",
            "error",
            "-ss",
            f"{max(0.0, start_sec):.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        capture_output=True,
        timeout=15,
    )
    if proc.returncode != 0 or not proc.stdout:
        return np.zeros(samples, dtype=np.float32), 0.0
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    if pcm.size == 0:
        return np.zeros(samples, dtype=np.float32), 0.0
    overall_rms = float(np.sqrt(np.mean(pcm * pcm)))
    win = max(1, pcm.size // max(1, samples))
    usable = (pcm.size // win) * win
    env = np.sqrt(np.mean(pcm[:usable].reshape(-1, win) ** 2, axis=1)) if usable >= win else np.abs(pcm)
    if env.size != samples:
        x_old = np.linspace(0.0, 1.0, max(1, env.size))
        x_new = np.linspace(0.0, 1.0, samples)
        env = np.interp(x_new, x_old, env).astype(np.float32)
    peak = float(np.max(env))
    if peak > 1e-6:
        env = (env / peak).astype(np.float32)
    return env, overall_rms


def find_word_silences(
    words: list[dict[str, Any]],
    start_sec: float,
    end_sec: float,
    *,
    threshold_sec: float = 0.35,
) -> list[tuple[float, float]]:
    """Return gaps >= threshold_sec between spoken words in [start_sec, end_sec]."""
    gaps: list[tuple[float, float]] = []
    prev_end = float(start_sec)
    for w in words:
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", 0.0))
        if we <= start_sec or ws >= end_sec:
            continue
        clamped_s = max(float(start_sec), ws)
        if clamped_s - prev_end >= threshold_sec:
            gaps.append((prev_end, clamped_s))
        prev_end = max(prev_end, min(float(end_sec), we))
    if end_sec - prev_end >= threshold_sec:
        gaps.append((prev_end, float(end_sec)))
    return gaps


def render_timeline_view_strip(
    ffmpeg_path: str,
    video_path: Path,
    start_sec: float,
    end_sec: float,
    *,
    cut_times: list[float] | None = None,
    words: list[dict[str, Any]] | None = None,
    n_frames: int = 8,
    label: str = "",
) -> Image.Image:
    """Render one filmstrip + RMS waveform + silence/word/cut-marker band as a PIL Image."""
    span = max(0.2, float(end_sec) - float(start_sec))
    times = np.linspace(start_sec, max(start_sec + 0.02, end_sec - 0.08), max(2, n_frames))

    cap = cv2.VideoCapture(str(video_path))
    thumbs: list[Image.Image] = []
    thumb_h = 128
    try:
        for ts in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(ts)) * 1000.0)
            ok, frm = cap.read()
            if not ok or frm is None:
                thumbs.append(Image.new("RGB", (96, thumb_h), (24, 24, 30)))
                continue
            rgb = cv2.cvtColor(frm, cv2.COLOR_BGR2RGB)
            tw = max(48, int(round(thumb_h * (rgb.shape[1] / max(1, rgb.shape[0])))))
            thumbs.append(Image.fromarray(rgb).resize((tw, thumb_h), Image.Resampling.LANCZOS))
    finally:
        cap.release()

    gap = 4
    pad_x = 24
    strip_w = max(920, sum(im.width for im in thumbs) + max(0, len(thumbs) - 1) * gap)
    canvas_w = strip_w + pad_x * 2
    head_h = 34
    wave_y = head_h + thumb_h + 18
    wave_h = 84
    canvas_h = wave_y + wave_h + 28

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (18, 20, 26, 255))
    d = ImageDraw.Draw(canvas, "RGBA")
    f_hd = load_editorial_font("Inter", 15, weight=700)
    f_sm = load_editorial_font("Inter", 11, weight=600)

    title_txt = f"{label + '  |  ' if label else ''}{video_path.name}   {start_sec:.2f}s -> {end_sec:.2f}s"
    d.text((pad_x, 8), title_txt, font=f_hd, fill=(235, 240, 248, 255))

    x_cur = pad_x
    for im in thumbs:
        canvas.paste(im, (x_cur, head_h))
        x_cur += im.width + gap
    draw_w = max(100, x_cur - gap - pad_x)

    def _tx(t_val: float) -> int:
        frac = max(0.0, min(1.0, (float(t_val) - start_sec) / span))
        return pad_x + int(round(frac * draw_w))

    # Waveform box + shaded speech silence gaps
    d.rectangle([pad_x, wave_y, pad_x + draw_w, wave_y + wave_h], fill=(28, 30, 38, 255))
    if words:
        for sa, sb in find_word_silences(words, start_sec, end_sec, threshold_sec=0.35):
            d.rectangle([_tx(sa), wave_y, _tx(sb), wave_y + wave_h], fill=(48, 76, 114, 120))

    env, rms = extract_audio_envelope(ffmpeg_path, video_path, start_sec, end_sec, samples=draw_w)
    mid_y = wave_y + wave_h // 2
    max_amp = max(8, wave_h // 2 - 6)
    pts_top = [(pad_x + i, mid_y - int(round(float(v) * max_amp))) for i, v in enumerate(env)]
    pts_bot = [(pad_x + i, mid_y + int(round(float(v) * max_amp))) for i, v in enumerate(env)]
    if len(pts_top) >= 2:
        d.polygon(pts_top + list(reversed(pts_bot)), fill=(135, 182, 250, 95))
        d.line(pts_top, fill=(140, 190, 255, 235), width=1)
        d.line(pts_bot, fill=(140, 190, 255, 235), width=1)

    # Word boundary ticks (non-overlapping labels above waveform)
    if words:
        last_lx = -999
        for w in words:
            ws = float(w.get("start", 0.0))
            we = float(w.get("end", 0.0))
            txt = str(w.get("word", "")).strip()
            if not txt or we <= start_sec or ws >= end_sec or (we - ws) < 0.05:
                continue
            cx = (_tx(max(start_sec, ws)) + _tx(min(end_sec, we))) // 2
            if cx - last_lx < 36:
                continue
            d.line([(cx, wave_y - 4), (cx, wave_y)], fill=(150, 160, 178, 200), width=1)
            d.text((cx + 2, wave_y - 15), txt[:14], font=f_sm, fill=(225, 230, 238, 240))
            last_lx = cx

    # Explicit cut markers in bright amber
    for ct in (cut_times or []):
        if start_sec <= ct <= end_sec:
            xc = _tx(ct)
            d.line([(xc, head_h), (xc, wave_y + wave_h)], fill=(255, 148, 56, 235), width=2)
            d.text((min(pad_x + draw_w - 58, xc + 4), wave_y + wave_h + 5), f"CUT {ct:.2f}s", font=f_sm, fill=(255, 178, 92, 255))

    d.text((pad_x, wave_y + wave_h + 5), f"RMS {rms:.4f}", font=f_sm, fill=(155, 165, 180, 235))
    return canvas.convert("RGB")


def render_cut_boundary_sheet(
    ffmpeg_path: str,
    video_path: Path,
    duration_sec: float,
    out_png: Path,
    *,
    cut_times: list[float] | None = None,
    words: list[dict[str, Any]] | None = None,
    max_windows: int = 5,
) -> Path | None:
    """Stack opening, key cut boundaries (+/-1.25s), and ending strips into one inspection PNG."""
    if duration_sec <= 0.3 or not video_path.exists():
        return None
    windows: list[tuple[float, float, str]] = []
    windows.append((0.0, min(duration_sec, 2.4), "OPENING (0-2.4s)"))
    valid_cuts = sorted({round(float(t), 3) for t in (cut_times or []) if 0.25 < float(t) < duration_sec - 0.25})
    budget = max(0, max_windows - 2)
    if valid_cuts and budget > 0:
        step = max(1, len(valid_cuts) // max(1, budget))
        chosen = valid_cuts[::step][:budget]
        for idx, ct in enumerate(chosen, 1):
            windows.append((max(0.0, ct - 1.25), min(duration_sec, ct + 1.25), f"CUT #{idx} @ {ct:.2f}s"))
    if duration_sec > 2.6:
        windows.append((max(0.0, duration_sec - 2.4), duration_sec, "ENDING"))

    strips = [
        render_timeline_view_strip(
            ffmpeg_path, video_path, s0, s1, cut_times=valid_cuts, words=words, label=lbl
        )
        for s0, s1, lbl in windows
    ]
    w_max = max(s.width for s in strips)
    h_tot = sum(s.height for s in strips) + max(0, len(strips) - 1) * 8
    sheet = Image.new("RGB", (w_max, h_tot), (12, 13, 18))
    y_cur = 0
    for s in strips:
        sheet.paste(s, (0, y_cur))
        y_cur += s.height + 8
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png)
    return out_png
