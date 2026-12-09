from __future__ import annotations

import json
from pathlib import Path
import zipfile
import pytest

from clipflow.db.models import TranscriptSegment


def test_compliance_validator_approval_gate_and_export(container, sample_video_path: Path):
    # Start with unverified source permission
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=False)
    source_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(source_id)

    camp = container.campaigns.create_campaign(
        {
            "title": "Strict Brand Rules",
            "cpm_usd": 2.0,
            "total_budget_usd": 1000.0,
            "remaining_budget_usd": 1000.0,
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "disclosure_required": True,
            "disclosure_text": "Paid Partnership • #ad",
            "required_hashtags": ["#BrandPartner", "#ad"],
            "forbidden_words": ["guaranteed"],
        }
    )

    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=source_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="This is guaranteed profit.",
                words_json=json.dumps([
                    {"word": "This", "start": 0.2, "end": 0.6},
                    {"word": "is", "start": 0.6, "end": 1.0},
                    {"word": "guaranteed", "start": 1.0, "end": 1.8},
                    {"word": "profit.", "start": 3.3, "end": 4.0},
                ]),
            )
        )

    clip = container.editor.create_clip_from_moment(
        source_id=source_id,
        campaign_id=camp["id"],
        title="Test Clip",
        trim_start_sec=0.0,
        trim_end_sec=4.5,
    )
    container.editor.render_clip(clip["id"])

    # Compliance must fail due to unverified source AND forbidden word "guaranteed"
    val1 = container.review.validate_compliance(clip["id"])
    assert val1["passed"] is False
    failed_rules = {c["rule_id"] for c in val1["checks"] if c["severity"] == "error"}
    assert "source_permission" in failed_rules
    assert "forbidden_words" in failed_rules

    with pytest.raises(ValueError, match="failed compliance validation"):
        container.review.approve_clip(clip["id"])

    # Fix source permission & correct caption word in Human Review
    container.ingestion.update_permissions(source_id, {"permission_verified": True})
    container.review.update_clip(
        clip["id"],
        {
            "captions_override": [
                {"word": "This", "start": 0.2, "end": 0.6},
                {"word": "is", "start": 0.6, "end": 1.0},
                {"word": "real", "start": 1.0, "end": 1.8},
                {"word": "growth.", "start": 1.9, "end": 2.6},
            ]
        },
    )
    container.editor.render_clip(clip["id"])

    approved = container.review.approve_clip(clip["id"], approved_by="ayesha", review_notes="Compliant")
    assert approved["review_status"] == "approved"
    assert approved["compliance_status"] == "passed"
    assert approved["approved_by"] == "ayesha"

    # Export SRT, VTT, metadata, and ZIP publish bundle
    exp = container.review.export_metadata_bundle(clip["id"])
    assert Path(exp["srt_path"]).exists()
    assert Path(exp["vtt_path"]).exists()
    assert Path(exp["bundle_zip_path"]).exists()
    with zipfile.ZipFile(exp["bundle_zip_path"], "r") as zf:
        names = set(zf.namelist())
        assert f"clip_{clip['id']}.mp4" in names
        assert f"clip_{clip['id']}.srt" in names
        assert "metadata.json" in names
