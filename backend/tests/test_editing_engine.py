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
