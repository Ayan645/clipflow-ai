"""Regression and contract tests for Continuous Engine Improvement Iteration 1."""

from __future__ import annotations

from pathlib import Path
import sys
import wave

import numpy as np

from clipflow.core.compositing import Compositor, Composition, composition_sfx_events
from clipflow.core.dialogue_direction import plan_auto_compositions
from clipflow.core.graphics_timeline import EditorialEvent
from clipflow.core.person_roto import extract_person_mattes
from clipflow.core.sound_design import (
    SoundDesignConfig,
    ensure_sfx_wav,
    plan_sfx_events,
)
from clipflow.services.editor import _composition_sound_config


def test_ae_sfx_synthesis_and_sound_ref_binding(tmp_path: Path) -> None:
    for name in ("reverse_whoosh", "sub_hit", "tape_stop", "ui_blip", "shutter"):
        wav_path = ensure_sfx_wav(name, tmp_path)
        assert wav_path.exists()
        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getframerate() == 48000
            assert wf.getnchannels() == 2
            assert wf.getnframes() > 2000

    words = [
        {"word": "I", "start": 0.4, "end": 0.6},
        {"word": "work", "start": 1.6, "end": 1.9},
        {"word": "18", "start": 2.0, "end": 2.3},
        {"word": "hours", "start": 2.3, "end": 2.7},
        {"word": "daily.", "start": 2.7, "end": 3.1},
        {"word": "Wait,", "start": 6.4, "end": 6.7},
        {"word": "why?", "start": 6.7, "end": 7.0},
        {"word": "It", "start": 7.6, "end": 7.8},
        {"word": "didn't", "start": 7.8, "end": 8.1},
        {"word": "record", "start": 8.1, "end": 8.5},
        {"word": "audio.", "start": 8.5, "end": 8.9},
    ]
    raw_comps = plan_auto_compositions(words, 12.0)
    assert len(raw_comps) == 2
    events = [EditorialEvent.model_validate(item) for item in raw_comps]
    sfx = composition_sfx_events(events, 12.0)
    assert [ev["name"] for ev in sfx] == ["ui_blip", "sub_hit"]

    cfg = _composition_sound_config(SoundDesignConfig(), events, 12.0, allowed=True)
    planned = plan_sfx_events(duration_sec=12.0, cut_times=[], beat_times=[], has_hook=False, cfg=cfg)
    assert [ev["name"] for ev in planned] == ["ui_blip", "sub_hit"]

    blocked = _composition_sound_config(SoundDesignConfig(), events, 12.0, allowed=False)
    assert blocked.sound_design_enabled is False


def test_compositor_light_wrap_bgr_contour_and_roto_safety(tmp_path: Path) -> None:
    # Check RGB -> BGR contour conversion + registered matte depth ordering.
    matte = np.zeros((160, 120, 4), dtype=np.uint8)
    matte[40:120, 35:85, :3] = 20
    matte[40:120, 35:85, 3] = 255

    cue = EditorialEvent(
        kind="depth_title",
        start=0.0,
        end=2.0,
        decision="depth-test",
        reason="Test contour BGR ordering and depth occlusion.",
        payload={
            "composition": {
                "version": 1,
                "layers": [
                    {
                        "id": "bg_word",
                        "kind": "text",
                        "x": 0.5,
                        "y": 0.5,
                        "size": [0.9, 0.25],
                        "text": "TEST",
                        "font": "Bebas Neue",
                        "font_px": 72,
                        "color": [255, 255, 255],
                    },
                    {
                        "id": "fg",
                        "kind": "roto_fg",
                        "x": 0.5,
                        "y": 0.5,
                        "size": [1.0, 1.0],
                        "matte": "person_mask",
                        "light_wrap": 0.3,
                        "contour_px": 3,
                        "contour_color": [240, 20, 40],  # Schema RGB pure red
                    },
                ],
            }
        },
    )
    plate = np.full((160, 120, 3), 210, dtype=np.uint8)
    comp = Compositor([cue], assets={"person_mask": matte})
    out = comp.apply(plate.copy(), 0.5)

    # Center torso covered by matte stays pristine; 1px scaled contour ring immediately outside x=35 (x=34) is red in BGR: R >> B.
    assert out[80, 60, 2] == 210
    ring_px = out[80, 34]
    assert int(ring_px[2]) > int(ring_px[0]) + 100

    # Empty matte / unsegmented host skips the entire roto_depth cue instead of painting over faces.
    blank_plate = np.zeros((160, 120, 3), dtype=np.uint8)
    no_roto_comp = Compositor([cue], assets={}, roto_cache_dir=None)
    untouched = no_roto_comp.apply(blank_plate.copy(), 0.5)
    assert int(untouched.max()) == 0


def test_auto_compositions_negative_controls_and_face_avoidance() -> None:
    # Quiet conversational storytelling without concrete stats or Q&A negation stays untouched.
    quiet = [
        {"word": "Sometimes", "start": 1.0, "end": 1.5},
        {"word": "you", "start": 1.6, "end": 1.8},
        {"word": "walk", "start": 2.4, "end": 2.9},
        {"word": "slowly", "start": 3.5, "end": 4.2},
        {"word": "home.", "start": 5.0, "end": 5.6},
    ]
    assert plan_auto_compositions(quiet, 9.0) == []

    # Fast-cut montage suppression (> 0.75 cuts/sec)
    stat_words = [
        {"word": "Over", "start": 2.0, "end": 2.2},
        {"word": "40", "start": 2.2, "end": 2.5},
        {"word": "percent", "start": 2.5, "end": 2.9},
        {"word": "grow", "start": 2.9, "end": 3.3},
    ]
    rapid_cuts = [i * 0.9 for i in range(1, 10)]
    assert plan_auto_compositions(stat_words, 10.0, cut_times=rapid_cuts) == []

    # Upper-left face forces automatic metric card to upper-right corner & populates protected box.
    comps = plan_auto_compositions(stat_words, 10.0, face_boxes=[(0.08, 0.12, 0.40, 0.42)])
    assert len(comps) == 1
    spec = Composition.model_validate(comps[0]["payload"]["composition"])
    assert spec.layers[0].x > 0.6
    assert spec.protected == [(0.08, 0.12, 0.40, 0.42)]


def test_apple_vision_roto_blank_frame_guard(tmp_path: Path) -> None:
    if sys.platform != "darwin":
        return
    blank = np.zeros((180, 120, 3), dtype=np.uint8)
    mattes = extract_person_mattes([blank], tmp_path, quality="balanced")
    assert mattes == [None]
