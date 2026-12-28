from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from clipflow.api import clips, moments, sources
from clipflow.db.models import SourceMedia, TranscriptSegment
from clipflow.services.moments import (
    MomentDetectionService,
    Sentence,
    _observed_word_clock,
    _opening_hook_text,
    timed_sentences,
)


LATE = (
    "We laid the brass plates on a flat bench to find why the brass plates warp?",
    "The brass plates flattened after the clamps moved closer to the edges.",
)
EARLY = (
    "Why did the copper sheets change shape when we warmed the copper sheets near the press?",
    "The copper sheets flattened after the clamps moved closer to the edges.",
)


def _timeline(lines, start, durations=(7.2, 5.8)):
    words = []
    for line, duration in zip(lines, durations):
        tokens = line.split()
        step = duration / len(tokens)
        words.extend(
            dict(word=word, start=round(start + i * step, 6),
                 end=round(start + (i + 1) * step, 6))
            for i, word in enumerate(tokens)
        )
        start += duration
    return words


def _fixture():
    return _timeline(LATE, 0.) + _timeline(EARLY, 40.)


def _rank(words=None, *, sentences=None, limit=2):
    if sentences is None:
        sentences = timed_sentences(words)
    service = SimpleNamespace(settings=SimpleNamespace(local_sentence_model=None))
    return MomentDetectionService._analyze_local_heuristic(
        service, sentences, [], [], None, 10, 18, limit
    )


def _ranges(rows):
    return [(r["start_sec"], r["end_sec"], r["retention_score"]) for r in rows]


def test_observed_early_hook_corrects_false_late_bonus_without_truncating_payoff():
    words = _fixture()
    assert [(w["start"], w["end"]) for w in words if w["word"].casefold() == "why"] == [
        (4.95, 5.4), (40., 40.45),
    ]
    rows = _rank(words)
    assert _ranges(rows) == [(40., 53., 86.8), (0., 13., 82.9)]
    assert _rank(words, limit=1)[0] == rows[0]
    assert rows[0]["verbatim_passage"] == " ".join(EARLY)
    assert rows[1]["verbatim_passage"] == " ".join(LATE)
    assert rows[0]["standalone_score"] == rows[1]["standalone_score"] == 100.
    assert rows[0]["campaign_relevance_score"] == rows[1]["campaign_relevance_score"] == 72.


@pytest.mark.parametrize("provenance", ("interpolated", "mixed", "legacy"))
def test_uncertain_word_clock_keeps_legacy_order_and_scores(provenance):
    words = _fixture()
    if provenance == "interpolated":
        words = [dict(w, timing_source="interpolated") for w in words]
        rows = _rank(words)
    elif provenance == "mixed":
        words[10] = dict(words[10], timing_source="interpolated")
        rows = _rank(words)
    else:
        # Existing callers may construct Sentence directly without measured words.
        sentences = [
            Sentence(s.segment_index, s.start_sec, s.end_sec, s.text,
                     s.unsafe_cut_before, s.unsafe_cut_after)
            for s in timed_sentences(words)
        ]
        rows = _rank(sentences=sentences)
    assert _ranges(rows) == [(0., 13., 86.8), (40., 53., 86.8)]


def test_opening_clock_is_relative_to_selected_range_and_crosses_sentence_boundary():
    words = _timeline(
        ("The thin sheet moved.", LATE[0]), 40., (2.8, 9.2)
    )
    sentences = timed_sentences(words)
    assert _opening_hook_text(sentences, 40., sentences[0].text.lower()) == (
        "the thin sheet moved. we"
    )
    early = timed_sentences(_timeline(
        ("The thin sheet moved.", EARLY[0]), 40., (2., 10.)
    ))
    assert "why" in _opening_hook_text(early, 40., early[0].text.lower())


@pytest.mark.parametrize(("finish", "prefix"), ((3.5, "we why?"), (3.501, "we")))
def test_only_completed_word_at_existing_opening_boundary_counts(finish, prefix):
    clock = _observed_word_clock([
        dict(word="We", start=40., end=40.5),
        dict(word="why?", start=43., end=40. + finish),
    ])
    sentence = Sentence(0, 40., 40. + finish, "We why?", observed_words=clock)
    assert _opening_hook_text([sentence], 40., "we why?") == prefix


@pytest.mark.parametrize("fault", ("overlap", "zero_duration", "interpolated"))
def test_nonobserved_or_ambiguous_timing_abstains_from_new_evidence(fault):
    words = _timeline(LATE, 0.)
    if fault == "overlap":
        words[1]["start"] = words[0]["end"] - .05
    elif fault == "zero_duration":
        words[1]["end"] = words[1]["start"]
    else:
        words[1]["timing_source"] = "interpolated"
    assert _observed_word_clock(words) is None


def test_real_detect_then_create_uses_selected_hook_not_manual_trim(container, tmp_path):
    words = _fixture()
    with container.db.session() as session:
        source = SourceMedia(
            title="Original metal workshop study",
            managed_path=str(tmp_path / "unused.mkv"),
            file_sha256="c" * 64,
            duration_sec=53.,
            permission_verified=True,
            transcription_status="completed",
        )
        session.add(source)
        session.flush()
        source_id = source.id
        session.add(TranscriptSegment(
            source_id=source_id, segment_index=0, start_sec=0., end_sec=53.,
            text=" ".join(w["word"] for w in words), words_json=json.dumps(words),
        ))
    (container.settings.scene_cache_dir / ("c" * 64 + ".scenes.json")).write_text("[]")
    container.settings.local_sentence_model = None
    app = FastAPI()
    app.state.ctx = container
    for router in (sources.router, moments.router, clips.router):
        app.include_router(router)
    with TestClient(app) as client:
        resp = client.post(
            f"/api/sources/{source_id}/detect-moments",
            json=dict(min_duration_sec=10, max_duration_sec=18, max_candidates=1,
                      use_gemini=False, async_job=False),
        )
        assert resp.status_code == 200, resp.text
        detected = resp.json()
        assert detected["analysis_method"] == "local_heuristic"
        [moment_id] = detected["created_moment_ids"]
        [moment] = client.get("/api/moments", params={"source_id": source_id}).json()
        assert moment["id"] == moment_id
        assert (moment["start_sec"], moment["end_sec"]) == (40., 53.)
        assert moment["verbatim_transcript"] == " ".join(EARLY)
        assert moment["grounding_verified"] is True
        created = client.post("/api/clips", json=dict(
            source_id=source_id, moment_id=moment_id,
            render_quality="draft", auto_render=False,
        ))
        assert created.status_code == 201, created.text
        assert (created.json()["trim_start_sec"], created.json()["trim_end_sec"]) == (40., 53.)
