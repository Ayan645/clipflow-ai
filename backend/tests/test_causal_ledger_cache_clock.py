"""Timed ledger text must not be exposed by a rounded animation tile."""
import numpy as np
import pytest
from clipflow.core.graphics_timeline import EditorialEvent
from clipflow.core.motion_layers import render_analytical_ledger
from clipflow.core.vox_graphics import plan_analytical_pillars
from clipflow.services.editor import _motion_overlay_clock


def event():
    words = [dict(word=t, start=a, end=b) for t, a, b in (
        ("We", .29, .5), ("need", .625, .916667),
        ("clear", 1.125, 1.583333), ("water,", 1.875, 2.405),
        ("we", 2.666667, 2.875), ("need", 3.041667, 3.333333),
        ("strong", 3.666667, 4.125), ("pumps.", 4.708333, 5.25),
    )]
    [e] = plan_analytical_pillars(words, 7.)
    assert e.payload["nodes"][0]["label"] == "clear water"
    return e


def glyph_count(e, sample):
    rgba = render_analytical_ledger(e, sample, 540, 960,
             safe_left=32, safe_right=460, protected_bottom=0, scale_factor=.5)
    assert rgba is not None
    # Actual first-node title band (rails are above and sublabels below).
    alpha = np.asarray(rgba)[774:794, 32:241, 3]
    return int((alpha > 5).sum())


@pytest.mark.parametrize("fps", [20, 30])
def test_real_painter_receives_no_future_ready_text(fps):
    ev = event()
    t = round(2.4 * fps) / fps
    assert t < ev.start + ev.payload["nodes"][0]["label_ready_offset"]
    old = round(t * 24) / 24
    assert old > 2.405
    assert glyph_count(ev, old) > 30
    _, actual = _motion_overlay_clock("ledger", ev, t)
    assert actual == t and glyph_count(ev, actual) == 0
    # The next real frame eventually reveals the phrase after its spoken end.
    _, following = _motion_overlay_clock("ledger", ev, t + 1 / fps)
    assert following > 2.405 and glyph_count(ev, following) > 30


def test_exact_tile_cannot_be_reused_on_next_frame_in_same_tick():
    ev = event()
    k0, q0 = _motion_overlay_clock("ledger", ev, 72 / 30)
    k1, q1 = _motion_overlay_clock("ledger", ev, 73 / 30)
    assert round((72 / 30) * 24) == round((73 / 30) * 24) == 58
    assert k0 == ("ledger_pts", 72/30) and k1 == ("ledger_pts", 73/30)
    assert k0 != k1 and q0 == 72/30 < 2.405 < q1 == 73/30
    assert _motion_overlay_clock("ledger", ev, 72 / 30) == (k0, q0)


def test_native_twenty_four_clock_is_identical():
    ev = event()
    for i in range(7 * 24):
        t = i / 24
        assert _motion_overlay_clock("ledger", ev, t) == (("ledger_pts", t), t)


@pytest.mark.parametrize("fps", [15, 20, 23.976, 25, 30, 60])
def test_timed_cache_uses_exact_frame_time(fps):
    ev = event()
    keys = set()
    for i in range(round(7 * fps)):
        t = i / fps
        key, s = _motion_overlay_clock("ledger", ev, t)
        assert s == t and key == ("ledger_pts", t)
        keys.add(key)
    assert len(keys) <= round(7 * fps)


@pytest.mark.parametrize("variant", ["counter", "stage", "legacy", "authored", "empty"])
def test_non_speech_ready_motion_keeps_old_nearest_clock(variant):
    ev = event()
    layer = "ledger"
    if variant in ("counter", "stage"):
        layer = "numeric_counter" if variant == "counter" else "stage_header"
    elif variant == "legacy":
        ev.payload["nodes"] = [{"label": "A"}, {"label": "B"}]
    elif variant == "authored":
        ev.payload["pattern"] = "authored"
    else:
        ev.payload = {}
    for t in (2.40, 2.433333, 2.45, 2.5):
        tick = round(t * 24)
        assert _motion_overlay_clock(layer, ev, t) == (tick, tick / 24)


def test_milestone_sublabel_readiness_uses_the_same_clock_without_retiming():
    ev = EditorialEvent(kind="ledger", start=.5, end=6.0, decision="History", reason="test",
        motion_offset=.25,
        payload={"pattern":"temporal_milestones","nodes":[{"label":"Build","sublabel":"3 YEARS",
                    "label_ready_offset":0., "sublabel_ready_offset":2.155}]})
    # At output t=2.4, local ledger clock=.5 earlier plus motion_offset .25;
    # local ready threshold 2.155 lies just after actual 2.15.
    key, sample = _motion_overlay_clock("ledger", ev, 2.4)
    assert sample - ev.start + ev.motion_offset < 2.155
    assert round(2.4*24)/24 - ev.start + ev.motion_offset > 2.155


def test_subframe_seek_and_revisit_use_stable_keys_not_nearest_bucket():
    ev = event()
    earlier, later = 2.404, 2.411
    assert round(earlier * 24) == round(later * 24)
    before = _motion_overlay_clock("ledger", ev, earlier)
    after = _motion_overlay_clock("ledger", ev, later)
    assert before != after
    assert glyph_count(ev, before[1]) == 0
    assert glyph_count(ev, after[1]) > 30
    assert _motion_overlay_clock("ledger", ev, earlier) == before


def test_no_delayed_onset_when_nearest_sample_rounds_backward():
    ev = event()
    ev.payload["nodes"][0]["label_ready_offset"] = 2.425 - ev.start
    t = 73 / 30
    old = round(t * 24) / 24
    assert old < 2.425 < t
    assert glyph_count(ev, old) == 0
    assert glyph_count(ev, _motion_overlay_clock("ledger", ev, t)[1]) > 30


def test_event_boundary_not_extended_by_quantized_frame():
    ev = event()
    _, q = _motion_overlay_clock("ledger", ev, ev.end)
    assert q == ev.end
    assert render_analytical_ledger(ev, q, 540, 960) is None
