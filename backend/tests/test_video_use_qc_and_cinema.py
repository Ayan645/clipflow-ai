"""Focused tests for video-use inspired timeline_view, cut-boundary QC, and cinema protection."""

from __future__ import annotations

from pathlib import Path
import subprocess
import wave

import cv2
import numpy as np

from clipflow.config import Settings
from clipflow.core.timeline_view import render_cut_boundary_sheet
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, MomentCandidate
from clipflow.services.director import EditingDirector
from clipflow.services.qc import ClipsQCService


def _make_synthetic_clip(
    tmp_path: Path,
    *,
    cut_sec: float = 2.0,
    dur_sec: float = 4.5,
    duplicate_cut: bool = False,
    black_flash_at_cut: bool = False,
    audio_step_at_cut: bool = False,
    ending_drop: bool = False,
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    fps = 24
    w, h = 320, 180
    n_frames = int(round(dur_sec * fps))
    sr = 16000
    t_ax = np.arange(int(round(dur_sec * sr)), dtype=np.float32) / sr
    if audio_step_at_cut:
        # Low hum then hard step to loud tone at cut boundary without fade
        audio = np.where(t_ax < cut_sec, 0.02 * np.sin(2 * np.pi * 120 * t_ax), 0.75 * np.sin(2 * np.pi * 440 * t_ax))
    elif ending_drop:
        audio = np.where(t_ax < dur_sec - 2.4, 0.45 * np.sin(2 * np.pi * 220 * t_ax), 0.02 * np.sin(2 * np.pi * 220 * t_ax))
    else:
        audio = 0.25 * np.sin(2 * np.pi * 220 * t_ax)

    wav = tmp_path / "synth.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.clip(audio * 32767.0, -32767, 32767).astype(np.int16).tobytes())

    vid = tmp_path / "synth_v.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    cut_fi = int(round(cut_sec * fps))
    for fi in range(n_frames):
        frm = np.zeros((h, w, 3), dtype=np.uint8)
        if black_flash_at_cut and abs(fi - cut_fi) <= 1:
            pass  # black flash right across cut
        elif duplicate_cut:
            frm[:, :] = (40, 90, 140)
            cv2.rectangle(frm, (60, 40), (140, 120), (220, 220, 220), -1)
        elif fi < cut_fi:
            frm[:, :] = (35, 70, 130)
            cv2.rectangle(frm, (40 + fi, 30), (120 + fi, 110), (235, 210, 180), -1)
        else:
            frm[:, :] = (130, 55, 35)
            cv2.circle(frm, (220 - (fi - cut_fi), 90), 42, (240, 240, 180), -1)
        writer.write(frm)
    writer.release()

    out = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(vid), "-i", str(wav), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    return out


def test_qc_catches_cut_boundary_defects_and_renders_timeline_view(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "qa.db")
    db.init_db()
    qc = ClipsQCService(db, Settings(data_dir=tmp_path / "data", _env_file=None))

    flash_mp4 = _make_synthetic_clip(tmp_path / "flash", black_flash_at_cut=True, audio_step_at_cut=True)
    sheet_png = tmp_path / "diag_flash.png"
    res = qc.inspect_rendered_sequence(
        flash_mp4,
        cut_times=[2.0],
        source_words=[{"word": "cinema", "start": 1.85, "end": 2.25}],
        beat_times=[1.0, 3.0],
        diagnostic_png=sheet_png,
    )
    codes = {i["code"] for i in res["issues"]}
    assert "cut_black_flash" in codes
    assert "cut_audio_step" in codes
    assert "midword_cut_boundary" in codes
    assert sheet_png.exists() and sheet_png.stat().st_size > 5000
    assert res["metrics"]["cuts_within_160ms_pct"] == 0.0

    dup_mp4 = _make_synthetic_clip(tmp_path / "dup", duplicate_cut=True, ending_drop=True)
    res2 = qc.inspect_rendered_sequence(dup_mp4, cut_times=[2.0])
    codes2 = {i["code"] for i in res2["issues"]}
    assert "duplicate_jump_cut" in codes2
    assert "ending_audio_drop" in codes2


def test_director_protects_cinema_and_plans_cut_refinements() -> None:
    director = EditingDirector()
    camp = Campaign(
        title="Once Upon a Time in Hollywood scenepack trailer",
        content_category="film",
        overlay_logo_allowed=True,
    )
    moment = MomentCandidate(start_sec=0.0, end_sec=30.0, duration_sec=30.0, category="story")
    dec = director.direct_clip(campaign=camp, moment=moment)
    opts = dec.clip_options()

    assert dec.framing_mode == "source_aspect"
    assert dec.subtitle_style == "none"
    assert not dec.professional_dialogue
    assert opts["style_overrides"]["caption_mode"] == "none"
    assert opts["style_overrides"]["speech_captions_enabled"] is False

    refined = director.plan_cut_refinements(
        {
            "issues": [
                {"code": "abrupt_trim_start", "time_sec": 1.15},
                {"code": "abrupt_trim_end", "time_sec": 9.85},
                {"code": "low_caption_contrast"},
            ]
        },
        trim_start=1.15,
        trim_end=9.85,
        words=[
            {"word": "opening", "start": 1.00, "end": 1.40},
            {"word": "payoff", "start": 9.70, "end": 10.10},
        ],
    )
    assert refined["trim_start_sec"] == 0.94
    assert refined["trim_end_sec"] == 10.22
    assert refined["style_patches"]["caption_auto_contrast"] is True
