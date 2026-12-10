import wave
from types import SimpleNamespace

import pytest

from clipflow.services.moments import resolve_sentence_ranges, timed_sentences


def test_resumes_last_complete_inference_block(container, tmp_path, monkeypatch):
    path = tmp_path / "input.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        for _ in range(3):
            wav.writeframes(b"\1\0" * (16000 * 60))
    calls = []

    def infer(path, model, backend, language=None):
        calls.append(language)
        if len(calls) == 2:
            raise RuntimeError("interrupted")
        return {"language": "en", "segments": [{"start_sec": 0, "end_sec": 1, "words": [], "text": "Hi."}]}

    service = container.transcription
    monkeypatch.setattr(service, "_infer", infer)
    args = dict(checkpoint_dir=tmp_path / "blocks")
    with pytest.raises(RuntimeError, match="interrupted"):
        service._transcribe_wav(path, "test", "test", **args)
    recovered = service._transcribe_wav(path, "test", "test", **args)
    assert calls == [None, "en", "en"]
    assert recovered["segments"][1]["start_sec"] > 115
    assert service._transcribe_wav(path, "test", "test", **args) == recovered
    assert len(calls) == 3


def test_sentence_ids_ground_opening_and_payoff():
    words = [dict(word=text, start=i, end=i + .9) for i, text in enumerate(["How?", "We", "won."])]
    sentences = timed_sentences(words)
    assert [(s.segment_index, s.text) for s in sentences] == [(0, "How?"), (1, "We won.")]
    item = SimpleNamespace(first_sentence_id=0, last_sentence_id=1, verbatim_opening_quote="How?", model_dump=dict)
    assert resolve_sentence_ranges([item], sentences, 2, 4) == [{"start_sec": 0, "end_sec": 2.9, "verbatim_passage": "How? We won."}]
    item.first_sentence_id = 99
    assert resolve_sentence_ranges([item], sentences, 2, 4) == []


def test_edits_preserve_source_and_output_clocks():
    from clipflow.core.graphics_timeline import GraphicsTimeline
    t = GraphicsTimeline(source_ranges=[(10,12),(20,23)], plate_duration_sec=5,
                         captions_override=[dict(word="yes", start=2.2, end=2.6)])
    edit = t.edit("Keep 1 to 4 seconds").edit("Move captions to 57%")
    assert edit.source_ranges == [(11,12),(20,22)]
    assert edit.plate_offset_sec == 1
    assert edit.captions_override[0].start == pytest.approx(1.2)
    assert t.source_ranges == [(10,12),(20,23)]
    assert edit.studio_patch()["trim_end_sec"] == 22
    with pytest.raises(ValueError):
        t.edit("Keep 0 to 6 seconds")


def test_renderer_child_env(tmp_path, monkeypatch):
    from clipflow.core.browser_graphics import render_environment
    monkeypatch.setenv("CLIPFLOW_SECRET_GEMINI_API_KEY", "test")
    assert "CLIPFLOW_SECRET_GEMINI_API_KEY" not in render_environment(tmp_path)
    assert render_environment(tmp_path)["HOME"] == str(tmp_path)


def test_face_placement_uses_nearest_clear_band():
    from clipflow.core.graphics_qc import caption_position
    assert caption_position(.7, []) == .7
    assert caption_position(.7, [(.35,.65,.6,.76)]) == .40


def test_quiet_cut_uses_middle_of_sustained_pause():
    import numpy as np
    from clipflow.services.transcription import quiet_cut
    wave = np.full(5000, 1000, dtype=np.int16)
    wave[1500:2500] = 0
    wave[4200:4250] = 0
    assert quiet_cut(wave, 1000) == 2000
