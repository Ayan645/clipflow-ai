from __future__ import annotations

import json
from pathlib import Path
import pytest

from clipflow.db.models import TranscriptSegment
from clipflow.services.analytics import compute_payout_breakdown


def test_payout_math_caps_minimums_and_fees():
    below = compute_payout_breakdown(
        eligible_views=900,
        cpm_usd=3.0,
        min_views_for_payout=1000,
        platform_fee_pct=10.0,
        max_payout_per_clip_usd=100.0,
        payout_cap_usd=None,
    )
    assert below["eligible_for_payout"] is False
    assert below["net_estimated_usd"] == 0.0

    capped = compute_payout_breakdown(
        eligible_views=100_000,
        cpm_usd=3.0,  # uncapped = $300
        min_views_for_payout=1000,
        platform_fee_pct=10.0,
        max_payout_per_clip_usd=200.0,  # cap deduction = $100
        payout_cap_usd=500.0,
    )
    assert capped["eligible_for_payout"] is True
    assert capped["cap_deduction_usd"] == 100.0
    assert capped["platform_fee_usd"] == 20.0
    assert capped["net_estimated_usd"] == 180.0


def test_distribution_approval_gate_submission_queue_and_http_api(client, sample_video_path: Path):
    # 1. Create Campaign via API
    camp_resp = client.post(
        "/api/campaigns",
        json={
            "title": "API Integration Campaign",
            "platform": "youtube_shorts",
            "cpm_usd": 2.5,
            "total_budget_usd": 1000,
            "remaining_budget_usd": 1000,
            "min_views_for_payout": 1000,
            "platform_fee_pct": 10.0,
            "max_clip_duration_sec": 60,
            "min_clip_duration_sec": 3,
            "disclosure_required": True,
            "required_hashtags": ["#ad"],
            "estimated_avg_views_per_clip": 10000,
            "estimated_minutes_per_clip": 15.0,
        },
    )
    assert camp_resp.status_code == 201
    camp = camp_resp.json()

    # 2. Ingest local source via API (without auto-transcribe so we don't download Whisper HF models in CI)
    ing_resp = client.post(
        "/api/sources/ingest-local",
        json={
            "file_path": str(sample_video_path),
            "title": "API Podcast",
            "permission_verified": True,
            "auto_transcribe": False,
        },
    )
    assert ing_resp.status_code == 201
    source_id = ing_resp.json()["source"]["id"]

    ctx = client.app.state.ctx
    with ctx.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=source_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="Real creators track eligible views separately.",
                words_json=json.dumps([
                    {"word": "Real", "start": 0.2, "end": 0.6},
                    {"word": "creators", "start": 0.6, "end": 1.1},
                    {"word": "track", "start": 3.3, "end": 3.6},
                    {"word": "views.", "start": 3.6, "end": 4.0},
                ]),
            )
        )

    # 3. Create & Render clip synchronously for deterministic test
    clip_resp = client.post(
        "/api/clips",
        json={
            "source_id": source_id,
            "campaign_id": camp["id"],
            "title": "Shorts Clip #ad",
            "trim_start_sec": 0.0,
            "trim_end_sec": 6.0,
            "auto_render": False,
        },
    )
    assert clip_resp.status_code == 201
    clip_id = clip_resp.json()["id"]

    render_resp = client.post(f"/api/clips/{clip_id}/render?async_job=false")
    assert render_resp.status_code == 200
    assert render_resp.json()["width"] == 1080

    # Distribution must be blocked BEFORE human approval
    blocked_dist = client.post(
        "/api/distribution/jobs",
        json={"clip_id": clip_id, "platform": "youtube_shorts", "mode": "manual_export"},
    )
    assert blocked_dist.status_code == 400
    assert "explicitly approved" in blocked_dist.json()["detail"]

    # 4. Approve clip
    appr_resp = client.post(
        f"/api/clips/{clip_id}/approve",
        json={"approved_by": "reviewer", "review_notes": "LGTM"},
    )
    assert appr_resp.status_code == 200
    assert appr_resp.json()["review_status"] == "approved"

    # 5. Official API attempt without YouTube OAuth credentials must fail honestly (no fake upload)
    api_fail = client.post(
        "/api/distribution/jobs",
        json={"clip_id": clip_id, "platform": "youtube_shorts", "mode": "official_api"},
    )
    assert api_fail.status_code == 201
    assert api_fail.json()["status"] == "failed"
    assert api_fail.json()["published_url"] is None
    assert "not configured" in api_fail.json()["error_message"]
    assert api_fail.json()["export_bundle_path"] is not None  # Manual fallback bundle generated!

    # 6. Manual export & recording real published URL creates Submission Queue entry
    dist_id = api_fail.json()["id"]
    rec_resp = client.post(
        f"/api/distribution/jobs/{dist_id}/record-url",
        json={"published_url": "https://youtube.com/shorts/realVideo123"},
    )
    assert rec_resp.status_code == 200
    assert rec_resp.json()["status"] == "published"

    subs = client.get("/api/distribution/submissions").json()
    assert len(subs) == 1
    assert subs[0]["published_url"] == "https://youtube.com/shorts/realVideo123"
    assert subs[0]["status"] == "pending_manual_submit"

    # 7. Analytics: eligible_views > raw_views must fail; valid raw vs eligible calculates cleanly
    bad_perf = client.post(
        "/api/analytics/performance",
        json={"clip_id": clip_id, "platform": "youtube_shorts", "raw_views": 1000, "eligible_views": 1500},
    )
    assert bad_perf.status_code == 400

    good_perf = client.post(
        "/api/analytics/performance",
        json={
            "clip_id": clip_id,
            "platform": "youtube_shorts",
            "raw_views": 12000,
            "eligible_views": 8000,  # 8 * $2.50 = $20 gross - 10% ($2) = $18 net est
            "creator_hours_override": 0.25,
        },
    )
    assert good_perf.status_code == 201
    assert good_perf.json()["earnings"]["net_estimated_usd"] == 18.0

    # Mark approved + paid payout
    client.patch(
        f"/api/analytics/earnings/{clip_id}",
        json={"approved_usd": 18.0, "paid_usd": 18.0},
    )
    summary = client.get("/api/analytics/summary").json()
    assert summary["totals"]["raw_views"] == 12000
    assert summary["totals"]["eligible_views"] == 8000
    assert summary["totals"]["paid_usd"] == 18.0
    assert summary["totals"]["net_revenue_per_hour_realized_usd"] == 72.0

    # Check system status endpoint & compiled SPA serving
    sys_status = client.get("/api/system/status")
    assert sys_status.status_code == 200
    assert sys_status.json()["hardware"]["video_encoder"] in ("h264_videotoolbox", "h264_nvenc", "libx264")

    spa_resp = client.get("/")
    assert spa_resp.status_code == 200
    assert "ClipFlow AI" in spa_resp.text
