from __future__ import annotations

import json
from pathlib import Path

from clipflow.db.models import TranscriptSegment
from clipflow.services.editor import compute_keep_segments
from clipflow.services.ingestion import probe_media


def test_conservative_silence_removal_remapping(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    wav_path = container.ingestion.ensure_audio_cached(ing["source"]["id"])

    # Words with a 1.6s true silent gap between 1.5s and 3.2s
    words = [
        {"word": "First", "start": 0.2, "end": 0.8},
        {"word": "phrase", "start": 0.8, "end": 1.4},
        {"word": "Second", "start": 3.3, "end": 4.0},
        {"word": "phrase", "start": 4.0, "end": 4.8},
    ]
    keeps, remapped = compute_keep_segments(
        words,
        wav_path,
        0.0,
        5.5,
        remove_silence=True,
        min_silence_ms=700,
        silence_threshold_db=-38.0,
        pad_ms=160,
    )
    assert len(keeps) == 2
    assert keeps[0].src_end <= 1.8
    assert keeps[1].src_start >= 3.0
    # Remapped second word must shift earlier while staying strictly ordered
    assert remapped[2]["start"] < 2.3
    assert remapped[2]["start"] > remapped[1]["end"]


def test_real_vertical_1080x1920_render_with_hardware_encoder(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    source_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(source_id)

    camp = container.campaigns.create_campaign(
        {
            "title": "Render Test Campaign",
            "disclosure_required": True,
            "disclosure_text": "Paid Partnership • #ad",
            "required_hashtags": ["#ad"],
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
        }
    )

    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=source_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.5,
                text="Hook test with real vertical rendering!",
                words_json=json.dumps([
                    {"word": "Hook", "start": 0.2, "end": 0.9},
                    {"word": "test", "start": 0.9, "end": 1.5},
                    {"word": "with", "start": 3.3, "end": 3.8},
                    {"word": "captions!", "start": 3.8, "end": 4.5},
                ]),
            )
        )

    clip = container.editor.create_clip_from_moment(
        source_id=source_id,
        campaign_id=camp["id"],
        title="Vertical Render Test",
        trim_start_sec=0.0,
        trim_end_sec=5.2,
    )
    result = container.editor.render_clip(clip["id"])

    out_path = Path(result["output_video_path"])
    assert out_path.exists() and out_path.stat().st_size > 10_000
    assert result["width"] == 1080
    assert result["height"] == 1920

    # Probe rendered MP4 with ffprobe to guarantee valid H.264 1080x1920 + AAC audio
    probed = probe_media(out_path)
    assert probed.width == 1080
    assert probed.height == 1920
    assert probed.video_codec == "h264"
    assert probed.has_audio is True
    assert probed.duration_sec >= 2.5

    detail = container.review.get_clip_detail(clip["id"])
    assert detail["thumbnail_path"] and Path(detail["thumbnail_path"]).exists()
    assert detail["captions_override"] is not None
    assert len(detail["captions_override"]) == 4
