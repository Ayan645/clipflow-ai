"""Protect an existing opted-in depth-title treatment from foreground ghosting."""

import cv2
import numpy as np
from PIL import Image, ImageDraw
import pytest

from clipflow.core.podcast_canvas import apply_behind_subject_title
from clipflow.core.typography import load_editorial_font
from clipflow.core.vox_graphics import extract_behind_subject_anchor


W, H = 540, 960


def _title(text, face_box):
    event = extract_behind_subject_anchor(
        [
            {"word": "Finally", "start": 1.0, "end": 1.33},
            {"word": "the", "start": 1.44, "end": 1.55},
            {"word": text, "start": 1.65, "end": 2.05},
        ],
        6.0, [face_box],
    )
    assert event is not None and event.kind == "depth_title"
    img = Image.new("RGBA", (W, H))
    dr = ImageDraw.Draw(img)
    font = load_editorial_font("Playfair Display", 160, weight=780)
    while dr.textbbox((0, 0), event.decision, font=font)[2] > W * .89:
        font = load_editorial_font("Playfair Display", font.size - 2, weight=780)
    dr.text((W / 2, H * .35), event.decision, font=font, anchor="mm", fill=(250, 234, 202, 255))
    return np.asarray(img)


def _synthetic_portrait(cx_frac, alternate=False):
    cx = int(W * cx_frac)
    yy, xx = np.mgrid[:H, :W]
    val = (100 + xx * .05 + yy * .015).astype(np.uint8)
    base = np.stack((val + 6, val + 24, val + 30), axis=-1)
    if alternate:
        base[:] = base[:, :, ::-1]
    cv2.rectangle(base, (15, 0), (24, H), (95, 122, 128), -1)
    cv2.rectangle(base, (504, 0), (513, H), (85, 112, 118), -1)
    matte = np.zeros((H, W), dtype=np.uint8)
    cv2.ellipse(matte, (cx, int(H * .346)), (round(W * .095), round(H * .115)), 0, 0, 360, 255, -1)
    cv2.rectangle(matte, (cx - 20, int(H * .43)), (cx + 20, int(H * .54)), 255, -1)
    cv2.ellipse(matte, (cx, int(H * .66)), (round(W * .17), round(H * .17)), 0, 0, 360, 255, -1)
    painted = np.full_like(base, (70, 40, 29))
    cv2.ellipse(painted, (cx, int(H * .346)), (round(W * .095), round(H * .115)), 0, 0, 360, (72, 93, 128), -1)
    cv2.ellipse(painted, (cx, int(H * .29)), (round(W * .094), round(H * .052)), 0, 0, 360, (27, 36, 54), -1)
    cv2.rectangle(painted, (cx - 18, int(H * .43)), (cx + 18, int(H * .54)), (61, 82, 120), -1)
    cv2.ellipse(painted, (cx, int(H * .66)), (round(W * .17), round(H * .17)), 0, 0, 360, (55, 88, 102), -1)
    for ex in (-18, 18):
        cv2.circle(painted, (cx + ex, int(H * .34)), 4, (20, 24, 28), -1)
    base[matte > 0] = painted[matte > 0]
    return base, matte


@pytest.mark.parametrize("text,position,alternate", [
    ("proof", .47, False),
    ("lost", .52, True),
])
def test_real_grabcut_depth_layer_paints_background_not_solid_subject(text, position, alternate):
    face = (position, .346, .22)
    title = _title(text, face)
    frame, silhouette = _synthetic_portrait(position, alternate)
    subject_core = (cv2.erode(silhouette, np.ones((29, 29), np.uint8)) > 0) & (title[:, :, 3] > 200)
    cv2.setRNGSeed(432)
    out = apply_behind_subject_title(frame.copy(), title, face_box=face, state={})
    changed = np.any(out != frame, axis=2)
    assert np.count_nonzero(subject_core) > 1000
    assert np.count_nonzero(changed & (silhouette == 0)) > 6000  # a real visible effect
    # At the eroded known interior, tolerate at most one 8-bit level of
    # resampling quantization and no widespread ghosting.
    delta = np.max(np.abs(out.astype(np.int16) - frame.astype(np.int16)), axis=2)
    assert int(delta[subject_core].max()) <= 1
    assert int(np.count_nonzero(changed & subject_core)) < np.count_nonzero(subject_core) * .005


def _rectangular_title():
    title = np.zeros((H, W, 4), dtype=np.uint8)
    title[280:400, 15:525] = (249, 235, 220, 255)
    return title


def _lock_matte(monkeypatch, x0):
    def grab(small, mask, *args):
        mask[:] = cv2.GC_BGD
        mask[44:160, x0:x0 + 40] = cv2.GC_FGD
    monkeypatch.setattr(cv2, "grabCut", grab)


def test_current_deep_core_protection_does_not_lag_temporal_matte(monkeypatch):
    frame = np.full((H, W, 3), 42, dtype=np.uint8)
    title = _rectangular_title()
    state = {}
    _lock_matte(monkeypatch, 54)
    before = apply_behind_subject_title(frame.copy(), title, face_box=(.5, .346, .22), state=state)
    assert not np.array_equal(before[320, 369], frame[320, 369])  # uncertain edge, keep feather
    _lock_matte(monkeypatch, 57)
    after = apply_behind_subject_title(frame.copy(), title, face_box=(.51, .346, .22), state=state)
    # This pixel moved from feather to proven interior. The old temporal
    # matte still has partial alpha; it must not cause solid foreground tint.
    assert np.array_equal(after[320, 369], frame[320, 369])
    assert 0 < state["prev_alpha"][80, 92] < 1.0
    # The actual newly covered narrow edge is still soft (no false matte).
    assert not np.array_equal(after[320, 384], frame[320, 384])
    assert np.count_nonzero(np.any(after != frame, axis=2)) > 30000


def test_existing_occlusion_and_uncertain_matte_guards_still_abstain(monkeypatch):
    base = np.full((H, W, 3), 42, dtype=np.uint8)
    title = _rectangular_title()
    face = (.5, .346, .22)
    assert np.array_equal(apply_behind_subject_title(base.copy(), np.zeros_like(title), face_box=face), base)
    tight = title.copy()
    tight[:, :180] = 0
    tight[:, 360:] = 0
    assert np.array_equal(apply_behind_subject_title(base.copy(), tight, face_box=(.5, .346, .5)), base)
    state = {}
    _lock_matte(monkeypatch, 55)
    first = apply_behind_subject_title(base.copy(), title, face_box=face, state=state)
    assert not np.array_equal(first, base)
    _lock_matte(monkeypatch, 20)
    jumped = apply_behind_subject_title(base.copy(), title, face_box=face, state=state)
    assert np.array_equal(jumped, base)  # uncertain matte, never force a title
    at_cut = apply_behind_subject_title(base.copy(), title, face_box=face, state=state, cut_reset=True)
    assert not np.array_equal(at_cut, base)  # new supported plate resets history
