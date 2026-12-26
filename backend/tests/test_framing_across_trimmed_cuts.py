"""Framing through an excised scene change. Synthetic squares stand in for detected faces."""
from pathlib import Path
from types import SimpleNamespace
import sys

import cv2
import numpy as np
import pytest

from clipflow.services import editor


def _keeps(seam):
    return [editor.KeepSegment(0, seam, 0, seam), editor.KeepSegment(3, 5, seam, seam + 2)]


def _frame(src_time, change):
    frame = np.zeros((180, 320, 3), dtype=np.uint8)
    cx = 72 if src_time < change else 248
    frame[66:114, cx-18:cx+18] = (226, 236, 246)
    return frame


def _tracks(monkeypatch, tmp_path, seam, change):
    # Supply observations, not an assertion about real-world face detection.
    class Camera:
        def set(self, prop, milliseconds):
            assert prop == cv2.CAP_PROP_POS_MSEC
            self.seconds = milliseconds / 1000.0

        def read(self):
            return True, _frame(self.seconds, change)

        def release(self):
            pass

    class SquareDetector:
        def detectMultiScale(self, gray, **_kwargs):
            yy, xx = np.where(gray > 200)
            return [(int(xx.min()), int(yy.min()), int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1)]

    # No models, codecs, network access or external sample media.
    (tmp_path / "haarcascade_frontalface_default.xml").touch()
    monkeypatch.setitem(sys.modules, "mediapipe", None)
    monkeypatch.setattr(cv2, "data", SimpleNamespace(haarcascades=str(tmp_path)))
    monkeypatch.setattr(cv2, "CascadeClassifier", lambda *_: SquareDetector())
    monkeypatch.setattr(cv2, "VideoCapture", lambda *_: Camera())
    return editor.analyze_framing_timeline(
        Path("synthetic"), _keeps(seam), [change], tmp_path, sample_fps=3, analysis_width=320
    )


def _frame_samples(seam, change, tracks, cuts, fps):
    result = []
    for n in range(int((seam - 0.38) * fps), int((seam + 0.38) * fps) + 1):
        t = n / fps
        src = t if t < seam else 3 + t - seam
        center = editor.interpolate_crop_center(tracks["cx_samples"], tracks["dt"], t, cuts)
        portrait = editor.EditorService._crop_vertical_frame(
            _frame(src, change), center, 102, 180, 320, 180, 102, 180
        )
        result.append((n, center, int(np.count_nonzero(portrait[:, :, 0] == 226))))
    return result


@pytest.mark.parametrize("seam", [1.0, 1.125])   # both on and between tracker samples
def test_incoming_retained_picture_owns_camera_at_edit(monkeypatch, tmp_path, seam):
    change = 2.25
    keeps = _keeps(seam)
    tracks = _tracks(monkeypatch, tmp_path, seam, change)
    visual_effect_cuts = editor._map_src_cuts_to_out_times([change], keeps)
    camera_cuts = editor._framing_cut_times([change], keeps, visual_effect_cuts, tracks["dt"])
    assert visual_effect_cuts == []  # don't introduce a burn, accent, or other authored event
    assert camera_cuts == [seam]
    assert tracks["cx_samples"][3] == pytest.approx(248 / 320 if seam == 1 else 72 / 320)
    for fps in (24, 30, 60):
        for n, center, pixels in _frame_samples(seam, change, tracks, camera_cuts, fps):
            assert center == pytest.approx((72 if n / fps < seam else 248) / 320)
            assert pixels == 48 * 36  # every retained output frame preserves the entire subject


@pytest.mark.parametrize("change", [1.125, 2, 3])
def test_one_known_cut_at_or_inside_trim_maps_only_to_camera(change):
    keeps = _keeps(1.125)
    # Visible cuts at 0.5 and 3.5 still move to their exact output times.
    cuts = [0.5, change, 3.5, change]
    visible = editor._map_src_cuts_to_out_times(cuts, keeps)
    assert visible == [0.5, 1.625]
    assert editor._framing_cut_times(cuts, keeps, visible, 1/3) == [0.5, 1.125, 1.625]
    assert visible == [0.5, 1.625]


@pytest.mark.parametrize("cuts", [[], [0.25], [1.5, 2], [0.25, 1.5, 2, 4.25]])
def test_no_new_camera_snap_for_jump_without_evidence_or_multiple_removed_cuts(cuts):
    keeps = _keeps(1.125)
    visible = editor._map_src_cuts_to_out_times(cuts, keeps)
    assert editor._framing_cut_times(cuts, keeps, visible, 1/3) == visible


def test_unbroken_source_keeps_existing_camera_and_smooth_motion():
    keeps = [editor.KeepSegment(0, 2, 0, 2), editor.KeepSegment(2, 4, 2, 4)]
    cuts = [0.25, 3.5]
    visible = editor._map_src_cuts_to_out_times(cuts, keeps)
    camera = editor._framing_cut_times(cuts, keeps, visible, 1/3)
    assert camera == cuts
    a, b = 0.35, 0.5
    assert a < editor.interpolate_crop_center([a, b], 1/3, 1/6, camera[1:]) < b

@pytest.mark.parametrize("middle_duration", [0.07, 0.16, 0.26])
def test_no_new_snap_for_two_joins_closer_than_a_tracker_interval(middle_duration):
    first_seam = 1.05
    second_seam = first_seam + middle_duration
    keeps = [
        editor.KeepSegment(0, first_seam, 0, first_seam),
        editor.KeepSegment(3, 3 + middle_duration, first_seam, second_seam),
        editor.KeepSegment(5, 8, second_seam, second_seam + 3),
    ]
    assert editor._framing_cut_times([2, 4], keeps, [], 1/3) == []


@pytest.mark.parametrize("nearby", [1.0, 3.125])
def test_keep_existing_snap_not_an_extra_snap_for_close_retained_cut(nearby):
    keeps = _keeps(1.125)
    cuts = [nearby, 2.25]
    visible = editor._map_src_cuts_to_out_times(cuts, keeps)
    assert len(visible) == 1
    assert editor._framing_cut_times(cuts, keeps, visible, 1/3) == visible


def test_require_enough_remaining_picture_and_a_sampling_clock():
    keeps = [editor.KeepSegment(0, 2, 0, 2), editor.KeepSegment(4, 4.08, 2, 2.08)]
    assert editor._framing_cut_times([3], keeps, [], 1/3) == []
    assert editor._framing_cut_times([3], keeps, [], 0) == []
    assert editor._framing_cut_times([float("nan")], _keeps(1.125), [], 1/3) == []
