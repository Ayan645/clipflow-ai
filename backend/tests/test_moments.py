from __future__ import annotations

import json
from pathlib import Path

from clipflow.db.models import TranscriptSegment
from clipflow.services.moments import (
    detect_scenes_cached,
    reconstruct_verbatim_transcript,
    verify_quote_grounding,
)


def test_pyscenedetect_and_verbatim_grounding(container, sample_video_path: Path):
    cuts = detect_scenes_cached(sample_video_path, container.settings.scene_cache_dir / "test.scenes.json")
    # Our synthetic video cuts from dark blue to dark red at ~3.5s
    assert any(2.8 <= c <= 4.2 for c in cuts), f"Expected cut near 3.5s, got {cuts}"

    # Verify anti-fabrication quote grounding
    transcript_window = "The biggest mistake creators make is ignoring retention in the first three seconds."
    assert verify_quote_grounding("biggest mistake creators make", transcript_window) is True
    assert verify_quote_grounding("I bought ten Ferraris yesterday", transcript_window) is False

    words = [
        {"word": "Why", "start": 0.2, "end": 0.5},
        {"word": "do", "start": 0.5, "end": 0.7},
        {"word": "creators", "start": 0.7, "end": 1.1},
        {"word": "quit?", "start": 1.1, "end": 1.5},
    ]
    text, s, e = reconstruct_verbatim_transcript(words, 0.1, 1.6)
    assert text == "Why do creators quit?"
    assert s == 0.2 and e == 1.5


def test_local_heuristic_moment_detection_with_campaign_filtering(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    source_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(source_id)

    camp = container.campaigns.create_campaign(
        {
            "title": "Creator Growth Campaign",
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "forbidden_words": ["scam"],
        }
    )

    # Seed realistic Whisper transcript segments on the synthetic source
    seg_data = [
        (0, 0.2, 2.5, "Why do 90% of creators quit before seeing results?", [
            {"word": "Why", "start": 0.2, "end": 0.5},
            {"word": "do", "start": 0.5, "end": 0.7},
            {"word": "90%", "start": 0.7, "end": 1.1},
            {"word": "of", "start": 1.1, "end": 1.3},
            {"word": "creators", "start": 1.3, "end": 1.7},
            {"word": "quit", "start": 1.7, "end": 2.0},
            {"word": "before", "start": 2.0, "end": 2.2},
            {"word": "seeing", "start": 2.2, "end": 2.35},
            {"word": "results?", "start": 2.35, "end": 2.5},
        ]),
        (1, 2.6, 5.2, "Actually the truth is consistency beats viral luck every single time.", [
            {"word": "Actually", "start": 2.6, "end": 3.0},
            {"word": "the", "start": 3.0, "end": 3.2},
            {"word": "truth", "start": 3.2, "end": 3.6},
            {"word": "is", "start": 3.6, "end": 3.8},
            {"word": "consistency", "start": 3.8, "end": 4.3},
            {"word": "beats", "start": 4.3, "end": 4.6},
            {"word": "viral", "start": 4.6, "end": 4.9},
            {"word": "luck.", "start": 4.9, "end": 5.2},
        ]),
    ]
    with container.db.session() as session:
        for idx, st, en, txt, words in seg_data:
            session.add(
                TranscriptSegment(
                    source_id=source_id,
                    segment_index=idx,
                    start_sec=st,
                    end_sec=en,
                    text=txt,
                    words_json=json.dumps(words),
                )
            )

    res = container.moments.detect_moments(
        source_id,
        campaign_id=camp["id"],
        min_duration_sec=3,
        max_duration_sec=60,
        use_gemini=False,
    )
    assert res["analysis_method"] == "local_heuristic"
    assert len(res["created_moment_ids"]) >= 1

    moments = container.moments.list_moments(source_id=source_id)
    assert moments[0]["grounding_verified"] is True
    assert "creators" in moments[0]["verbatim_transcript"].lower()
