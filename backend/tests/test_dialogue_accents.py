import numpy as np
import pytest

from clipflow.core.dialogue_direction import dialogue_accent_sfx, plan_dialogue_accent, plan_reveal_context
from clipflow.core.motion_layers import finish_dialogue_accent
from clipflow.core.podcast_canvas import compose_podcast
from clipflow.core.sound_design import _synth_sfx_samples, SAMPLE_RATE
from clipflow.core.typography import render_editorial_subtitle_strip
from clipflow.db.models import Campaign, MomentCandidate
from clipflow.services.director import EditingDirector
from types import SimpleNamespace


def cues(line, start=0.0, step=.24):
    return [
        {"word": text, "start": start + index * step, "end": start + (index + .9) * step}
        for index, text in enumerate(line.split())
    ]


def test_dialogue_reversal_locks_effect_and_foley_to_spoken_word():
    words = cues("Why did it stop?") + cues("We didn’t save the file.", 1.8)
    event = plan_dialogue_accent(words, 8)
    assert event is not None
    assert event.payload["word"] == "save"
    assert event.start == pytest.approx(2.28)
    assert event.end == pytest.approx(words[6]["end"], abs=.0001)
    audio = dialogue_accent_sfx(event)
    assert audio["t"] + .045 == pytest.approx(event.start)
    pcm = _synth_sfx_samples(audio["name"])
    assert pcm.shape == (round(.34 * SAMPLE_RATE), 2)
    assert np.max(np.abs(pcm)) <= .89
    assert np.array_equal(pcm, _synth_sfx_samples(audio["name"]))
    assert not np.array_equal(pcm[:, 0], pcm[:, 1])
    assert .044 <= np.argmax(np.max(np.abs(pcm), axis=1)) / SAMPLE_RATE <= .075

    ramp = np.repeat(np.arange(256, dtype=np.uint8)[None, :, None], 3, axis=2)
    assert np.array_equal(finish_dialogue_accent(ramp, event, event.start), ramp)
    finished = finish_dialogue_accent(ramp, event, event.start + .09)
    assert (finished[0, 0] == 0).all() and (finished[0, -1] == 255).all()
    assert (finished[0, 128] > 128).all()


@pytest.mark.parametrize("followup", ["We found the file.", "I didn't know the answer.", "We didn't lose it?"])
def test_no_stinger_for_flat_answers_filler_or_unanswered_questions(followup):
    assert plan_dialogue_accent(cues("What happened?") + cues(followup, 1.4), 8) is None


def test_original_audio_policy_and_preservation_disable_automatic_accents():
    director = EditingDirector()
    campaign = Campaign(title="Studio", content_category="streamer_vod", overlay_logo_allowed=True)
    moment = MomentCandidate(start_sec=1, end_sec=20, duration_sec=19, category="hook")
    assert director.direct_clip(campaign=campaign, moment=moment).dialogue_accents
    campaign.music_policy = "original_only"
    assert not director.direct_clip(campaign=campaign, moment=moment).dialogue_accents
    campaign.music_policy = "permitted_stream"
    campaign.editing_rules = "Original audio only. No SFX."
    assert not director.direct_clip(campaign=campaign, moment=moment).dialogue_accents
    campaign.editing_rules = "Preserve original footage."
    assert not director.direct_clip(campaign=campaign, moment=moment).dialogue_accents


def test_reveal_caption_stays_inside_safe_strip():
    word = [{"word": "misunderstood", "start": 1.0, "end": 1.2}]
    image, _ = render_editorial_subtitle_strip(
        540, 72, word, 0, "streamer_reaction", 90, "#FAF5EB", "#FAF5EB",
        safe_left=34, safe_right=460, scale_factor=.5, subtitle_animation="dialogue_accent", anim_progress=.82,
    )
    x0, y0, x1, y1 = image.getbbox()
    assert 20 <= x0 < x1 <= 475 and 0 < y0 < y1 < 72


def test_reveal_context_uses_camera_cuts_and_keeps_the_edge_of_the_picture():
    event = plan_dialogue_accent(cues("What just happened?") + cues("I didn't save the whole file.", 2.0), 10)
    assert event is not None
    context = plan_reveal_context(event, [.4, 4.0, 8.0])
    assert context is not None
    assert context.start == .4 and context.end == 4.0
    assert plan_reveal_context(event, [.4, 8.0]) is None

    picture = np.zeros((180, 320, 3), np.uint8)
    picture[:, -64:, 1] = 214
    plan = {"banner": {"detected": False}, "professional_dialogue": True,
            "speaker_samples": [(2.5, True, [(0.38, 0.43, 0.2, 0.1)])]}
    shot = SimpleNamespace(out_start=0, out_end=4, shot_type="single_closeup")
    cropped = compose_podcast(picture, plan, shot, 90, 160, t_out=2.5)
    revealed = compose_podcast(picture, plan, shot, 90, 160, t_out=2.5, keep_reveal_context=True)
    assert cropped[:, :, 1].max() == 0
    assert revealed[:, :, 1].max() == 214
