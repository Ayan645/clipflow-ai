"""Regression for one shared render-clock beat used by effects and SFX."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from clipflow.core.effects import EffectsProcessor
from clipflow.core.sound_design import plan_sfx_events
from clipflow.db.models import Clip, SourceMedia
from clipflow.services import editor, moments


class _PlanningComplete(Exception):
    """Interrupt the render after both planners have consumed the beat."""


@pytest.mark.parametrize(
    ("source_peaks", "expected"),
    [
        ([(67, 1.0), (74, 0.8)], {"film_burn": [4.0], "sfx": [3.86]}),
        ([(67, 1.0)], {"film_burn": [], "sfx": []}),
    ],
    ids=["strongest-retained-beat", "no-beat-from-removed-audio"],
)
def test_energy_burn_and_sfx_follow_kept_timeline(
    container, tmp_path, monkeypatch, source_peaks, expected
):
    # Half-second source bins: idx 67 centers on 33.75s (discarded);
    # idx 74 centers on 37.25s (retained -> 4.0s in the output).
    bins = [0.0] * 82
    for index, energy in source_peaks:
        bins[index] = energy
    keeps = [
        editor.KeepSegment(30.25, 32.25, 0.0, 2.0),
        editor.KeepSegment(35.25, 40.25, 2.0, 7.0),
    ]
    video = tmp_path / "stub.mp4"
    wav = tmp_path / "stub.wav"
    video.touch()
    wav.touch()
    with container.db.session() as session:
        src = SourceMedia(
            title="Synthetic timing input",
            managed_path=str(video),
            audio_wav_path=str(wav),
            file_sha256=hashlib.sha256(b"").hexdigest(),
            duration_sec=41.0,
            has_audio=True,
        )
        session.add(src)
        session.flush()
        clip = Clip(
            source_id=src.id,
            title="Beat timeline check",
            trim_start_sec=30.25,
            trim_end_sec=40.25,
            crop_mode="single_speaker",
            hook_text="",
            hook_style="none",
            style_overrides_json=json.dumps({
                "film_burn_intensity": 0.8,
                "sound_design": {
                    "sound_design_enabled": True,
                    "film_burn_sfx": True,
                    "sfx_intensity": 0.3,
                    "whoosh_on_cuts": False,
                },
            }),
        )
        session.add(clip)
        session.flush()
        clip_id = clip.id

    monkeypatch.setattr(moments, "compute_wav_energy_bins", lambda *_a, **_kw: bins)
    monkeypatch.setattr(editor, "compute_keep_segments", lambda *_a, **_kw: (keeps, []))
    monkeypatch.setattr(
        editor,
        "detect_hardware",
        lambda *_a: SimpleNamespace(
            ffmpeg_path="stub", ffprobe_path="stub", cv_sample_fps=4, cv_analysis_width=320
        ),
    )
    monkeypatch.setattr(
        editor, "analyze_active_speaker_centers", lambda *_a, **_kw: ([0.5], 0.25)
    )
    monkeypatch.setattr(
        editor, "probe_media", lambda *_a: SimpleNamespace(width=640, height=360)
    )
    monkeypatch.setattr(editor, "ensure_sfx_wav", lambda *_a: wav)
    monkeypatch.setattr(
        editor, "subprocess", SimpleNamespace(run=lambda *_a, **_kw: SimpleNamespace(returncode=0))
    )

    result = {}

    def capture_sfx(**kwargs):
        events = plan_sfx_events(**kwargs)
        result["sfx"] = [event["t"] for event in events if event["name"] == "film_burn"]
        return events

    def capture_effects(*args, **kwargs):
        result["film_burn"] = EffectsProcessor(*args, **kwargs).beat_times
        raise _PlanningComplete

    monkeypatch.setattr(editor, "plan_sfx_events", capture_sfx)
    monkeypatch.setattr(editor, "EffectsProcessor", capture_effects)
    with pytest.raises(_PlanningComplete):
        container.editor.render_clip(clip_id, quality="draft")

    assert result == expected
