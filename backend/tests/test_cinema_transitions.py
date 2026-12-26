"""Unit tests for Eisencut-adapted cinema transitions, rejection logic, rationing, and transition audit."""

import cv2
import numpy as np

from clipflow.core.cinema_transitions import (
    assess_transition_suitability,
    audit_transition_frames,
    ration_transitions,
    uncovered_rim,
)


def _textured(val: int, w: int = 320, h: int = 180, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), val, dtype=np.int16)
    noise = rng.integers(-28, 29, size=(h, w, 3), dtype=np.int16)
    return np.clip(base + noise, 0, 255).astype(np.uint8)


def test_rejects_unsuitable_transitions_and_accepts_motivated_burn():
    flat = np.full((180, 320, 3), 240, dtype=np.uint8)
    dark = _textured(35, seed=1)
    mid = _textured(95, seed=2)
    bright = _textured(225, seed=3)

    # Short shot -> fallback to cut
    r_short = assess_transition_suitability("dissolve", dark, mid, 0.4, 2.0)
    assert r_short["chosen"] == "cut" and r_short["fits"] is False

    # Flat/blank frame -> fallback to cut
    r_flat = assess_transition_suitability("film_burn", flat, dark, 2.0, 2.0)
    assert r_flat["chosen"] == "cut"

    # Bright highlight clips under film burn -> rejected
    r_bright = assess_transition_suitability("film_burn", bright, mid, 2.0, 2.0)
    assert r_bright["chosen"] == "cut"

    # Dark-to-mid motivated tonal shift -> accepted
    r_ok = assess_transition_suitability("film_burn", dark, mid, 2.0, 2.0)
    assert r_ok["chosen"] == "film_burn" and r_ok["fits"] is True

    # Extreme swing dissolve -> rejected
    r_diss = assess_transition_suitability("dissolve", dark, bright, 2.0, 2.0)
    assert r_diss["chosen"] == "cut"


def test_ration_transitions_spaces_and_caps_fancy_cuts():
    decs = [
        {"chosen": "film_burn", "reason": "ok", "match": {"good": 0.9}},
        {"chosen": "dissolve", "reason": "ok", "match": {"good": 0.8}},
        {"chosen": "match_cut", "reason": "ok", "match": {"good": 0.7}},
        {"chosen": "dissolve", "reason": "ok", "match": {"good": 0.6}},
        {"chosen": "film_burn", "reason": "ok", "match": {"good": 0.5}},
    ]
    out = ration_transitions(decs, max_fancy_ratio=0.40)
    fancy = [i for i, d in enumerate(out) if d["chosen"] != "cut"]
    assert len(fancy) <= 2
    assert all(abs(a - b) > 1 for a, b in zip(fancy, fancy[1:]))


def test_audit_transition_frames_catches_blank_runs():
    good = [_textured(80 + i * 3, seed=i + 1) for i in range(6)]
    assert audit_transition_frames(good)["blank_run"] == 0

    bad = [good[0], good[1], np.zeros((180, 320, 3), dtype=np.uint8), np.zeros((180, 320, 3), dtype=np.uint8), np.zeros((180, 320, 3), dtype=np.uint8), good[-1]]
    rep = audit_transition_frames(bad)
    assert rep["blank_run"] == 3 and rep["passed"] is False


def test_uncovered_rim_zero_for_identical_centered_pose():
    assert uncovered_rim((0.5, 0.5, 0.35), (0.5, 0.5, 0.35), 16 / 9) == 0.0
