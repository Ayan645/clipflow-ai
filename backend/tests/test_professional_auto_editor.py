from types import SimpleNamespace

import numpy as np

from clipflow.core.podcast_canvas import compose_podcast, lock_camera_composition, professional_caption_lane
from clipflow.core.typography import exclusive_word_timings, render_editorial_subtitle_strip
from clipflow.db.models import Campaign, MomentCandidate
from clipflow.services.director import EditingDirector


def test_automatic_dialogue_keeps_original_rhythm_and_avoids_generic_effects():
    campaign = Campaign(title="Studio interview", content_category="interview", overlay_logo_allowed=True)
    moment = MomentCandidate(start_sec=0, end_sec=30, duration_sec=30, category="story")
    decision = EditingDirector().direct_clip(campaign=campaign, moment=moment)
    options = decision.clip_options()
    style = options["style_overrides"]
    assert options["crop_mode"] == "auto_podcast_director"
    assert options["hook_style"] == "none"
    assert style["professional_dialogue"] and style["caption_mode"] == "single_word"
    assert not style["punch_in_zoom"]
    assert not decision.effects.has_any_effect()
    assert decision.sound.dialogue_enhance and not decision.sound.sound_design_enabled

    campaign.editing_rules = "Preserve original footage"
    guarded = EditingDirector().direct_clip(campaign=campaign, moment=moment)
    assert guarded.preserve_original_edit and not guarded.professional_dialogue


def test_shot_aware_composition_preserves_both_edges_and_crops_solo_once():
    frame = np.zeros((180, 320, 3), dtype=np.uint8)
    frame[:, :130] = (0, 0, 180)
    frame[:, 130:190] = (0, 180, 0)
    frame[:, 190:] = (180, 0, 0)
    solo = [(0.5, 0.40, 0.25, 0.02)]
    group = [(0.16, 0.40, 0.24, 0.03), (0.82, 0.42, 0.23, 0.01)]
    plan = {
        "professional_dialogue": True,
        "banner": {"detected": False},
        "speaker_samples": [(0.2, True, solo), (0.9, True, solo), (1.2, True, group), (1.9, True, group)],
    }
    lock_camera_composition(plan, [1.0], 2.0)
    shot = SimpleNamespace(out_start=0, out_end=2, shot_type="wide_twoshot")
    one = compose_podcast(frame, plan, shot, 90, 160, t_out=0.75)
    assert (one[4, 45] == [0, 180, 0]).all()
    assert (one[-4, 45] == [0, 180, 0]).all()
    both = compose_podcast(frame, plan, shot, 90, 160, t_out=1.2)
    assert (both[69, 1] == [0, 0, 180]).all()
    assert (both[69, -2] == [180, 0, 0]).all()
    assert (both[4, 45] == [22, 20, 19]).all()


def test_captions_preserve_silence_and_do_not_overlap_or_accumulate():
    cues = exclusive_word_timings([
        {"word": "one two", "start": 0.2, "end": 0.31},
        {"word": "three", "start": 0.30, "end": 0.34},
        {"word": "four", "start": 0.8, "end": 1.3},
    ], 1.0)
    assert [c["word"] for c in cues] == ["one", "two", "three", "four"]
    assert [c["end"] for c in cues[1:]] == [0.3, 0.34, 1.0]
    assert not any(c["start"] <= 0.55 < c["end"] for c in cues)
    image, _ = render_editorial_subtitle_strip(
        540, 72, [{"word": "responsibility"}], 0, "streamer_reaction", 90,
        "#FAF5EB", "#FAF5EB", safe_left=45, safe_right=495, scale_factor=0.5,
        font_family="Montserrat", font_weight=800, subtitle_animation="steady",
    )
    left, top, right, bottom = image.getbbox()
    assert left >= 35 and right <= 505 and top > 0 and bottom < 72


def test_closeup_places_word_above_face_and_filters_distant_small_detection():
    frame = np.full((180, 320, 3), (40, 60, 80), dtype=np.uint8)
    face = (0.60, 0.58, 0.45, 0.01)
    incidental = (0.83, 0.40, 0.11, 0.0)
    plan = {
        "professional_dialogue": True, "banner": {"detected": False},
        "speaker_samples": [(0.1, True, [face, incidental]), (0.9, True, [face, incidental])],
    }
    lock_camera_composition(plan, [], 1.0)
    shot = SimpleNamespace(out_start=0, out_end=1, shot_type="wide_twoshot")
    assert professional_caption_lane(plan, 0.5) == 0.21
    assert np.array_equal(compose_podcast(frame, plan, shot, 90, 160, t_out=0.5)[0, 0], frame[0, 0])
