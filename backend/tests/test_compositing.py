from types import SimpleNamespace

import numpy as np
import pytest

from clipflow.core.compositing import Compositor, Key, composition_events, composition_sfx_events, sample
from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline


def event(layers, **kwargs):
    return EditorialEvent(
        kind="diagram", start=1, end=4, decision="test", reason="render test",
        payload={"composition": {"layers": layers, **kwargs}},
    )


def test_interpolation_preserves_step_and_curve_endpoints():
    hold = [Key(t=0,value=0), Key(t=1,value=1,ease="hold")]
    bold = [Key(t=0,value=0), Key(t=1,value=1,ease="bezier",bezier=(.14,1,.26,1))]
    assert sample(hold,.999,0) == 0
    assert sample(hold,1,0) == 1
    assert sample(bold,.35,0) > .75
    assert sample(bold,0,99) == 0 and sample(bold,1,99) == 1
    for mode in ("spring","overshoot"):
        values = [sample([Key(t=0,value=0), Key(t=1,value=1,ease=mode)], i/100,0) for i in range(101)]
        assert values[-1] == 1 and 1 < max(values) < 1.2


def test_layers_are_seekable_and_resolution_aligned():
    composition = event([
        {"id":"pivot","kind":"group","x":.5,"y":.5,
         "tracks":{"rotation":[{"t":0,"value":0},{"t":1,"value":90}]}},
        {"id":"child","parent":"pivot","kind":"rect","x":.15,"size":[.1,.06],"color":[123,83,44]},
    ])
    comp = Compositor([composition])
    def paint(width,height,clock):
        return comp.apply(np.zeros((height,width,3),np.uint8),clock)
    assert not paint(270,480,.999).any()
    assert not paint(540,960,4).any()
    first = paint(270,480,2)
    paint(270,480,1.4)
    assert np.array_equal(first,paint(270,480,2))
    large = paint(540,960,2)
    center = lambda im: np.argwhere(im[:,:,2]>50).mean(axis=0)/list(im.shape[:2])
    assert center(first) == pytest.approx(center(large),abs=.004)
    assert center(large)[0] > .55 and center(large)[1] == pytest.approx(.5,abs=.004)


def test_alpha_matte_occlusion_and_protected_pixels():
    pixels=np.zeros((90,60,4),np.uint8)
    pixels[:]=(20,100,245,255)
    matte=np.zeros_like(pixels)
    matte[:,25:,3]=255
    cue=event([
        {"id":"graphic","kind":"rect","x":.5,"y":.5,"size":[.5,.22],"color":[22,220,80]},
        {"id":"subject","kind":"asset","asset":"person","matte":"mask","x":.5,"y":.5,"size":[.4,.23]},
    ],protected=[[.48,.48,.52,.52]])
    plate=np.full((480,270,3),30,np.uint8)
    fallback=Compositor([cue],{"person":pixels})
    assert np.array_equal(fallback.apply(plate.copy(),2),plate)
    painted=Compositor([cue],{"person":pixels,"mask":matte}).apply(plate.copy(),2)
    assert np.array_equal(painted[240,135],plate[240,135])
    assert tuple(painted[240,100]) == (80,220,22)
    assert tuple(painted[240,169]) == (20,100,245)


def test_sample_and_quad_use_original_plate_pixels():
    plate=np.zeros((480,270,3),np.uint8)
    plate[:96,:54]=(21,203,250)
    cue=event([
        {"id":"cover","kind":"rect","x":.10,"y":.10,"size":[.2,.2],"color":[0,0,255]},
        {"id":"loupe","kind":"sample","x":.6,"y":.6,"size":[.30,.19],
         "source_rect":[.02,.02,.19,.19],"clip":"ellipse","feather":1.0,
         "quad":[[0,.05],[1,0],[.94,.95],[.03,1]]},
    ])
    output=Compositor([cue]).apply(plate,2)
    assert tuple(output[288,162]) == (21,203,250)
    assert tuple(output[246,125]) == (0,0,0)


def test_source_clock_publishes_only_kept_portions_and_preserves_phase():
    keeps=[SimpleNamespace(src_start=1,src_end=2,out_start=0,out_end=1),
           SimpleNamespace(src_start=3,src_end=4,out_start=1,out_end=2)]
    cue=event([{"id":"line","kind":"path","points":[[0,0],[1,1]]}],clock="source")
    cue.start=1.5
    scheduled=composition_events([cue.model_dump()],keeps)
    assert [(e.start,e.end,e.motion_offset) for e in scheduled] == [(.5,1,0),(1,2,1.5)]
    timeline=GraphicsTimeline(source_ranges=[(1,2),(3,4)],plate_duration_sec=2,editorial_events=scheduled,captions_override=[])
    assert GraphicsTimeline.model_validate_json(timeline.model_dump_json()) == timeline
    assert not composition_events([cue.model_dump()],keeps,allowed=False)


@pytest.mark.parametrize("quality", ["draft", "final"])
def test_protected_region_excludes_contours_and_shadows_without_inventing_an_edge(quality):
    layer = {"id": "title", "kind": "rect", "x": .5, "y": .5, "size": [.6, .5],
             "contour_px": 10, "shadow": 6, "light_wrap": .5, "color": [20, 50, 80]}
    plate = np.full((480, 270, 3), 128, np.uint8)
    plain = Compositor([event([layer], quality=quality)]).apply(plate.copy(), 2)
    cue = event([layer], quality=quality, protected=[[.4, .35, .6, .65]])
    actual = Compositor([cue]).apply(plate.copy(), 2)
    expected = plain.copy()
    expected[168:312, 108:162] = plate[168:312, 108:162]
    assert np.array_equal(actual, expected)


def test_live_matte_follows_each_60fps_picture_and_quality(monkeypatch, tmp_path):
    calls = []

    def segment(frames, cache, quality):
        calls.append(quality)
        return [frames[0][:, :, 0].copy()]

    monkeypatch.setattr("clipflow.core.compositing.extract_person_mattes", segment)
    layers = [{"id": "bg", "kind": "rect", "x": .5, "y": .5, "size": [1, 1]},
              {"id": "subject", "kind": "roto_fg", "x": .5, "y": .5}]
    comp = Compositor([event(layers), event(layers), event(layers, quality="final")], roto_cache_dir=tmp_path)
    for t, x in [(1., 20), (1 + 1/60, 90), (1., 60)]:
        plate = np.zeros((160, 120, 3), np.uint8)
        plate[:, x-5:x+5, 0] = 255
        result = comp.apply(plate, t)
        assert tuple(result[80, x]) == (255, 0, 0)
    assert calls == ["balanced", "accurate"] * 3


def test_proxy_matte_scales_to_output_and_empty_mask_skips_background():
    mask = np.zeros((80, 60, 4), np.uint8)
    plate = np.zeros((160, 120, 3), np.uint8)
    cue = event([{"id": "bg", "kind": "rect", "x": .5, "y": .5, "size": [1, 1]},
                 {"id": "fg", "kind": "roto_fg", "matte": "person", "x": .5, "y": .5}])
    assert not Compositor([cue], {"person": mask}).apply(plate.copy(), 2).any()
    mask[:, 30:, 3] = 255
    result = Compositor([cue], {"person": mask}).apply(plate.copy(), 2)
    assert result[80, 30].any() and not result[80, 90].any()


@pytest.mark.parametrize(("offset", "expected"), [
    (None, [0]), (0.25, [0.25]), (1, []), (1.5, []), (2, [1]), (2.375, [1.375]), (3, []),
])
def test_sound_contact_follows_keep_ranges_without_retriggering(offset, expected):
    keeps = [SimpleNamespace(src_start=1, src_end=2, out_start=0, out_end=1),
             SimpleNamespace(src_start=3, src_end=4, out_start=1, out_end=2)]
    cue = event([{"id": "marker", "kind": "ellipse"}], clock="source",
                sound_ref="detail-contact", sound_contact_sec=offset)
    kept = composition_events([cue.model_dump()], keeps)
    sounds = composition_sfx_events(kept)
    assert [item["t"] for item in sounds] == expected
    assert all(item.get("verified_contact", False) == (offset is not None) for item in sounds)
