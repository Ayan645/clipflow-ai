"""The audible crest of a built-in transition should land on its picture cut."""
from __future__ import annotations

from pathlib import Path
import wave

import numpy as np
import pytest

from clipflow.core.sound_design import SoundDesignConfig, ensure_sfx_wav, plan_sfx_events


def _plan(cuts, *, duration=6.0, **cfg):
    options = {"sound_design_enabled": True, "sfx_intensity": 0.3,
               "whoosh_on_cuts": True, "film_burn_sfx": False, "impact_on_hooks": False}
    return plan_sfx_events(duration_sec=duration, cut_times=cuts, beat_times=[],
                           has_hook=False, cfg=SoundDesignConfig(**(options | cfg)))


def test_transition_crest_lands_on_each_retained_cut(tmp_path: Path):
    cuts = [0.75, 2.625, 4.667]
    events = _plan(cuts)
    assert [event["name"] for event in events] == ["swoosh"] * len(cuts)
    # Inspect the actual PCM delivered to the FFmpeg mix, independent of
    # the synthesis envelope or the amount of lead-in used by the planner.
    with wave.open(str(ensure_sfx_wav("swoosh", tmp_path)), "rb") as audio:
        rate = audio.getframerate()
        pcm = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
        per_sample_power = np.square(pcm.reshape(-1, audio.getnchannels()).astype(float)).mean(axis=1)
    n = round(0.020 * rate)  # Short-time energy, not a single noise spike.
    powers = np.r_[0.0, np.cumsum(per_sample_power)]
    crest = (np.argmax(powers[n:] - powers[:-n]) + n / 2) / rate
    for cut, event in zip(cuts, events):
        delay = round(event["t"] * 1000) / 1000  # Native mixer's ms clock.
        assert delay + crest == pytest.approx(cut, abs=0.01)


def test_no_mistimed_accent_if_the_lead_in_does_not_fit():
    assert _plan([0.08, 0.24]) == []
    [later] = _plan([0.08, 0.24, 0.75])
    assert later == _plan([0.75])[0]
    [boundary] = _plan([0.29])
    assert boundary["t"] == 0.0


def test_no_transition_on_the_output_endpoint_or_beyond():
    assert _plan([1.0, 1.04], duration=1.0) == []


def test_authored_start_is_still_a_start_and_not_a_crest():
    custom = {"t": 0.12, "name": "swoosh", "gain_db": -26.0}
    assert _plan([0.65], structural_sfx_only=True, structural_sfx_events=[custom]) == [custom]


@pytest.mark.parametrize("cuts, options", [([], {}), ([1.0], {"whoosh_on_cuts": False}),
                                           ([1.0], {"sound_design_enabled": False}),
                                           ([1.0], {"sfx_intensity": 0.0})])
def test_no_effect_when_the_mix_does_not_call_for_one(cuts, options):
    assert _plan(cuts, **options) == []
