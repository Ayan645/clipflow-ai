from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from clipflow.db.models import TranscriptSegment


def test_autopilot_blocks_unverified_footage_and_ineligible_campaign(client, sample_video_path: Path):
    client.put("/api/system/settings", json={"creator_country": "IN", "audience_country": "GLOBAL"})

    unverified = client.post(
        "/api/sources/ingest-local",
        json={"file_path": str(sample_video_path), "permission_verified": False, "auto_transcribe": False},
    ).json()["source"]

    blocked_src = client.post(
        "/api/autopilot/produce",
        json={"source_id": unverified["id"], "async_job": False},
    )
    assert blocked_src.status_code == 403

    us_only = client.post(
        "/api/campaigns",
        json={
            "title": "US Only Blocked In India",
            "cpm_usd": 5.0,
            "total_budget_usd": 2000.0,
            "creator_allowed_countries": ["US"],
            "creator_restricted_countries": ["IN"],
        },
    ).json()

    blocked_camp = client.post(
        "/api/autopilot/produce",
        json={"source_id": unverified["id"], "campaign_id": us_only["id"], "async_job": False},
    )
    assert blocked_camp.status_code == 400


def test_end_to_end_14_step_autopilot_queue_and_batch_inbox_workflow(client, tmp_path: Path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg required")

    # Build a 13s 1280x720 source so two distinct ranked moments can be generated cleanly
    long_mp4 = tmp_path / "autopilot_source.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=#1e3a5f:s=1280x720:d=13.0:r=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=13.0:sample_rate=48000",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(long_mp4),
        ],
        check=True,
        capture_output=True,
    )

    client.put("/api/system/settings", json={"creator_country": "IN", "audience_country": "GLOBAL"})
    camp = client.post(
        "/api/campaigns",
        json={
            "title": "India Podcast Clipping Autopilot",
            "cpm_usd": 3.0,
            "total_budget_usd": 3000.0,
            "min_clip_duration_sec": 5,
            "max_clip_duration_sec": 12,
            "disclosure_required": True,
            "disclosure_text": "Paid Partnership • #ad",
            "required_hashtags": ["#ad"],
            "creator_allowed_countries": ["GLOBAL"],
            "audience_allowed_countries": ["GLOBAL"],
        },
    ).json()

    ing = client.post(
        "/api/sources/ingest-local",
        json={
            "file_path": str(long_mp4),
            "permission_verified": True,
            "auto_transcribe": False,
        },
    ).json()
    src_id = ing["source"]["id"]

    # Seed verified transcript segments directly (keeps unit test independent of downloading/running Whisper)
    ctx = client.app.state.ctx
    ctx.ingestion.ensure_audio_cached(src_id)
    with ctx.db.session(immediate=True) as session:
        from clipflow.db.models import SourceMedia

        src = session.get(SourceMedia, src_id)
        src.transcription_status = "completed"
        src.language = "en"
        session.add_all([
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.2,
                end_sec=6.0,
                text="Why do 85% of podcasters miss this huge growth secret!",
                words_json=json.dumps([
                    {"word": "Why", "start": 0.2, "end": 0.8},
                    {"word": "do", "start": 0.8, "end": 1.3},
                    {"word": "85%", "start": 1.3, "end": 2.0},
                    {"word": "of", "start": 2.0, "end": 2.5},
                    {"word": "podcasters", "start": 2.5, "end": 3.4},
                    {"word": "miss", "start": 3.4, "end": 4.0},
                    {"word": "this", "start": 4.0, "end": 4.6},
                    {"word": "growth", "start": 4.6, "end": 5.2},
                    {"word": "secret!", "start": 5.2, "end": 6.0},
                ]),
            ),
            TranscriptSegment(
                source_id=src_id,
                segment_index=1,
                start_sec=6.5,
                end_sec=12.4,
                text="Actually that mistake doubles revenue per hour cleanly.",
                words_json=json.dumps([
                    {"word": "Actually", "start": 6.5, "end": 7.2},
                    {"word": "that", "start": 7.2, "end": 7.8},
                    {"word": "mistake", "start": 7.8, "end": 8.6},
                    {"word": "doubles", "start": 8.6, "end": 9.4},
                    {"word": "revenue", "start": 9.4, "end": 10.3},
                    {"word": "per", "start": 10.3, "end": 10.9},
                    {"word": "hour", "start": 10.9, "end": 11.6},
                    {"word": "cleanly.", "start": 11.6, "end": 12.4},
                ]),
            ),
        ])

    # Queue persistent autopilot_produce job & process through worker queue
    q_res = client.post(
        "/api/autopilot/produce",
        json={
            "campaign_id": camp["id"],
            "source_id": src_id,
            "top_n": 2,
            "preview_quality": "draft",
            "use_gemini": False,
            "social_account_label": "@indie_clips_in",
            "async_job": True,
        },
    )
    assert q_res.status_code == 200
    assert q_res.json()["queued"] is True

    ran = ctx.queue.run_pending_once()
    assert ran is True

    clips = client.get(f"/api/clips?campaign_id={camp['id']}").json()
    assert len(clips) >= 1
    clip_ids = [c["id"] for c in clips]
    assert all(c["render_quality"] == "draft" for c in clips)
    assert all(c["review_status"] == "pending_review" for c in clips)
    assert all(c["processing_time_sec"] > 0 for c in clips)
    assert all(c["social_account_label"] == "@indie_clips_in" for c in clips)

    # Batch approve MUST refuse draft renders before final 1080p render
    b_app_draft = client.post(
        "/api/clips/batch",
        json={"clip_ids": clip_ids, "action": "approve", "approved_by": "qa"},
    ).json()
    assert b_app_draft["succeeded"] == 0
    assert b_app_draft["failed"] == len(clip_ids)

    # Batch upgrade to Final 1080x1920 render -> then Batch Approve -> then Prepare ZIP Submissions
    b_fin = client.post(
        "/api/clips/batch",
        json={"clip_ids": clip_ids, "action": "render_final"},
    ).json()
    assert b_fin["succeeded"] == len(clip_ids)
    assert all(r["width"] == 1080 for r in b_fin["results"])

    b_app = client.post(
        "/api/clips/batch",
        json={"clip_ids": clip_ids, "action": "approve", "approved_by": "ayesha"},
    ).json()
    assert b_app["succeeded"] == len(clip_ids)

    b_sub = client.post(
        "/api/clips/batch",
        json={"clip_ids": clip_ids, "action": "prepare_submissions"},
    ).json()
    assert b_sub["succeeded"] == len(clip_ids)
    for r in b_sub["results"]:
        assert Path(r["bundle_zip_path"]).exists()
        assert r["submission_id"] is not None
