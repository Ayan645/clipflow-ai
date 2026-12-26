"""Tests for Cutpoint-adapted ScoreTracker, KillFeedDetector, Menu suppression, and idempotent rescoring."""

import shutil

import cv2
import numpy as np
import pytest

from clipflow.core.visual_events import (
    GAMEPLAY_SCORE_RULES,
    KillFeedDetector,
    OVERLAY_SCORE_RULES,
    SCORE_ROI_PRESETS,
    ScoreRules,
    ScoreTracker,
    analyze_visual_highlights,
    is_menu_frame,
    ocr_roi_tsv,
    rescore_candidates_with_events,
)


def test_score_tracker_accepts_held_score_and_rejects_clock_and_bounce_misread():
    rules = ScoreRules(max_step=1, digits=2, max_values=12, hold_sec=10.0, confirm_reads=2)
    tr = ScoreTracker(rules=rules, slot_px=40.0)

    # Score slot at x=100: holds 0 for 12s, brief misread 8 at t=6s coalesced, then climbs to 1 and holds.
    for t in (0, 2, 4, 8, 10, 12):
        tr.see(float(t), "hud", [(100.0, "0", 0.92)])
    tr.see(6.0, "hud", [(100.0, "8", 0.85)])  # transient misread bounced back!
    for t in (14, 16, 18, 20, 22, 24, 26):
        tr.see(float(t), "hud", [(100.0, "1", 0.95)])

    # Clock slot at x=300: ticks rapidly -> must be auto-disabled!
    val = 60
    for t in range(0, 28, 1):
        if t % 2 == 0:
            val -= 1
        tr.see(float(t), "hud", [(300.0, str(val), 0.95)])

    events, stats = tr.finish()
    assert stats["hud@300"]["disabled"] is True
    assert stats["hud@100"]["disabled"] is False
    assert len(events) == 1
    assert events[0]["from_value"] == 0 and events[0]["to_value"] == 1
    assert events[0]["t"] == 14.0


def test_score_tracker_masks_menu_reads_and_repeated_values():
    tr = ScoreTracker(rules=ScoreRules(hold_sec=8.0, confirm_reads=2, max_step=2))
    for t in range(0, 14, 2):
        tr.see(float(t), "top", [(80.0, "5", 0.9)])
    # Menu frame shows bogus "6" briefly -> masked out!
    menu = {14.0, 16.0}
    tr.see(14.0, "top", [(80.0, "6", 0.95)])
    tr.see(16.0, "top", [(80.0, "6", 0.95)])
    for t in range(18, 30, 2):
        tr.see(float(t), "top", [(80.0, "5", 0.9)])
    events, _ = tr.finish(menu)
    assert events == []


def test_killfeed_deduplicates_and_ignores_menu_frames():
    det = KillFeedDetector(cooldown_sec=3.0, min_conf=0.55)
    det.see(1.0, [("PlayerA killed PlayerB", 0.88)], is_menu=False)
    det.see(2.0, [("PlayerA killed PlayerB", 0.90)], is_menu=False)  # duplicate within cooldown
    det.see(5.0, [("PlayerA killed PlayerB", 0.90)], is_menu=False)  # new event after cooldown
    det.see(8.0, [("Victory Royale", 0.95)], is_menu=True)  # suppressed during menu
    det.see(10.0, [("Triple Kill!", 0.91)], is_menu=False)
    assert [e["type"] for e in det.events] == ["player_kill", "player_kill", "multikill"]

    blank = np.full((90, 160, 3), 20, dtype=np.uint8)
    assert is_menu_frame(blank, "") is True
    assert is_menu_frame(np.random.default_rng(1).integers(0, 255, (90, 160, 3), dtype=np.uint8), "Settings Resume Quit") is True


def test_rescore_candidates_is_idempotent_and_preserves_podcast_without_events():
    cands = [
        {"id": 1, "start_sec": 0.0, "end_sec": 14.0, "retention_score": 70.0},
        {"id": 2, "start_sec": 20.0, "end_sec": 35.0, "retention_score": 55.0},
        {"id": 3, "start_sec": 40.0, "end_sec": 55.0, "retention_score": 60.0},
    ]
    # Podcast with zero visual events: untouched ranking!
    no_ev = rescore_candidates_with_events(cands, [])
    assert [c["id"] for c in no_ev] == [1, 3, 2]

    events = [
        {"t": 25.0, "type": "multikill", "confidence": 0.95},
        {"t": 27.0, "type": "score", "confidence": 0.95},
        {"t": 40.5, "type": "banner", "confidence": 0.90},  # inside lookahead of #2 (35 + 10) too!
    ]
    r1 = rescore_candidates_with_events(cands, events)
    r2 = rescore_candidates_with_events(r1, events)  # idempotent check!
    assert r1[0]["id"] == 2
    assert r1[0]["retention_score"] == r2[0]["retention_score"]
    assert r1[0]["score_pre_events"] == 55.0


def test_score_roi_preset_validation_and_yellow_banner_ocr_fallback(tmp_path):
    assert {"top_center", "top_left", "bottom_left"} <= set(SCORE_ROI_PRESETS)
    with pytest.raises(ValueError):
        analyze_visual_highlights(tmp_path / "none.mp4", score_roi_preset="invalid_corner")

    ocr_bin = shutil.which("tesseract")
    if ocr_bin:
        canvas = np.full((120, 420, 3), (38, 42, 48), dtype=np.uint8)
        cv2.putText(canvas, "TRIPLE KILL", (24, 78), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 220, 255), 4, cv2.LINE_AA)
        items = ocr_roi_tsv(canvas, ocr_bin, enable_contrast_fallback=True)
        joined = " ".join(t for _, t, _ in items).lower()
        assert "triple" in joined or "kill" in joined
