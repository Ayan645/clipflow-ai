"""Caption-free native reveal evidence on generated pixels; no decoder or encoder."""
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline
from clipflow.core.screen_reveal import PixelBox, ScreenReveal, paint_reveal, reveal_has_editorial_conflict
from clipflow.services.editor import EditorService

W, H, FPS = 540, 960, 24
SAFE = PixelBox(32, 70, 460, 750)
CAPTION = PixelBox(0, 575, 540, 655)


def panel_frame(index, *, panel=True, rail_busy=False, empty_panel=False, ambiguous=False):
    frame = np.full((H,W,3),(31,35,42), np.uint8)
    dx = max(0,index-24)//3

    def draw(y):
        x = 102+dx
        cv2.rectangle(frame,(x,y),(x+319,y+220),(213,232,244),-1)
        if not empty_panel:
            for row, length in enumerate((170,128,149,95)):
                yy = y+64+row*27
                cv2.rectangle(frame,(x+50,yy),(x+50+length,yy+6),(45,40,65),-1)
        if rail_busy:
            cv2.rectangle(frame,(x+28,y+18),(x+120,y+25),(45,40,65),-1)
            cv2.rectangle(frame,(x+28,y+187),(x+120,y+198),(45,40,65),-1)

    if panel:
        draw(245)
        if ambiguous:
            draw(510)
    return frame


def test_confirmed_geometry_paints_visible_tracked_motion_then_exits_on_cut():
    tracker = ScreenReveal(W,H,FPS,SAFE)
    marks = []
    for i in range(68):
        original = panel_frame(i,panel=24 <= i < 50)
        composite = original.copy()
        mark = tracker.observe(composite, i, cut=i==50, protected=(CAPTION,))
        if mark:
            paint_reveal(composite, mark)
            changed = np.any(composite != original, axis=2)
            ys, xs = np.nonzero(changed)
            assert 0 < len(xs) and len(np.where(changed[CAPTION.top:CAPTION.bottom])[0]) == 0
            assert mark.rail.left <= min(xs) <= max(xs) < mark.rail.right
            assert mark.rail.top <= min(ys) <= max(ys) < mark.rail.bottom
            marks.append((i, mark.rail, len(xs)))
        else:
            assert np.array_equal(composite, original)
    assert [i for i,_,_ in marks] == list(range(26,50))
    assert marks[10][2] > 4*marks[0][2]  # not just a static face/screen box
    assert marks[-1][1].left-marks[0][1].left >= 5
    assert len(tracker.events) == 1
    event, = tracker.events
    assert event.kind == "diagram" and event.decision == "tracked_screen_reveal"
    assert event.start == 26/FPS and event.end == 50/FPS
    assert event.payload["evidence"] == "observed_panel_pixels"
    assert event.payload["first_region"]["width"] == pytest.approx(.594, abs=.01)
    assert len(event.motion) == 2
    # The returned artifact is a normal portable timeline, not a new caption mode.
    tl = GraphicsTimeline(plate_duration_sec=68/FPS, captions_override=[], editorial_events=tracker.events)
    assert GraphicsTimeline.model_validate_json(tl.model_dump_json()).editorial_events == [event]


@pytest.mark.parametrize("case", ["quiet", "starting_ui", "busy_rails", "no_inner_evidence",
                                   "multiple_candidates", "reserved_caption_bands", "blocked"])
def test_no_graphic_without_new_unambiguous_protected_safe_evidence(case):
    tracker = ScreenReveal(W,H,FPS,SAFE)
    for i in range(38):
        plate = panel_frame(
            i, panel=case=="starting_ui" or (i>=24 and case!="quiet"),
            rail_busy=case=="busy_rails", empty_panel=case=="no_inner_evidence",
            ambiguous=case=="multiple_candidates",
        )
        zones = ((PixelBox(0,230,W,470),) if case=="reserved_caption_bands" else (CAPTION,))
        assert tracker.observe(plate,i,blocked=case=="blocked",protected=zones) is None
    tracker.finish(38/FPS)
    assert not tracker.events


@pytest.mark.parametrize("loss", ["no_evidence", "cut_even_same_pixels", "protected", "blocked", "uncached_cut"])
def test_loses_track_without_reusing_previous_geometry(loss):
    tracker = ScreenReveal(W,H,FPS,SAFE)
    for i in range(32):
        observed = tracker.observe(panel_frame(i,panel=i>=24),i)
    assert observed is not None
    frame = panel_frame(32,panel=loss!="no_evidence")
    if loss=="uncached_cut":
        # Whole-plate discontinuity with the same still-visible panel.
        frame[0:230] = 210
        frame[470:] = 210
    assert tracker.observe(
        frame,32,cut=loss=="cut_even_same_pixels",blocked=loss=="blocked",
        protected=(PixelBox(0,230,W,470),) if loss=="protected" else (),
    ) is None
    assert tracker.events[0].end == 32/FPS


@pytest.mark.parametrize("flag,expected", [(None,False),(False,False),("true",False),(1,False),(True,True)])
def test_mode_requires_explicit_boolean_on_actual_editor_config(flag,expected):
    vis = EditorService._resolve_clip_visual_config(
        None, None, SimpleNamespace(), None, override_dict={"tracked_screen_reveal_enabled":flag}
    )
    assert vis["tracked_screen_reveal_enabled"] is expected

@pytest.mark.parametrize(("kind","painted","expected"), [
    ("depth_title", False, True),
    ("depth_title", True, False),
    ("title", False, False),  # the existing unrelated plan guard stays in place
])
def test_advisory_depth_does_not_starve_arming_but_real_depth_paint_does(kind, painted, expected):
    # The panel arrives 0.16s after the planner note ends, less than the
    # 0.22s blank confirmation. A note alone must not interrupt readiness.
    events = [EditorialEvent(kind=kind,start=1.51,end=4.01,decision="editorial title",reason="synthetic")]
    tracker = ScreenReveal(W,H,FPS,SAFE)
    for i in range(108):
        t = i/FPS
        blocked = reveal_has_editorial_conflict(events,t,depth_title_in_paint=painted and 1.51<=t<4.01)
        tracker.observe(panel_frame(i-76,panel=i>=100),i,blocked=blocked)
    tracker.finish(108/FPS)
    assert bool(tracker.events) is expected
    if expected:
        assert tracker.events[0].start == 102/FPS

def test_existing_authored_graphic_at_frame_center_owns_the_rail():
    start = 100/FPS
    center = start + .5/FPS
    cue = EditorialEvent(kind="diagram",start=start+.005,end=center+.03,
                         decision="ordinary insert",reason="synthetic")
    assert not reveal_has_editorial_conflict([cue],start,depth_title_in_paint=False)
    assert reveal_has_editorial_conflict([cue],start,frame_center=center,depth_title_in_paint=False)
    assert not reveal_has_editorial_conflict([cue],cue.end,frame_center=cue.end+.5/FPS,depth_title_in_paint=False)
