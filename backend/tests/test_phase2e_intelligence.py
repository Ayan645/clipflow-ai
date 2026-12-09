from __future__ import annotations

import json
from pathlib import Path

import pytest

from clipflow.db.models import ApiUsageLog


def test_earnings_intelligence_accounts_api_costs_rejections_and_feedback_loop(client, sample_video_path: Path):
    client.put("/api/system/settings", json={"creator_country": "IN", "audience_country": "GLOBAL"})

    ing = client.post(
        "/api/sources/ingest-local",
        json={"file_path": str(sample_video_path), "permission_verified": True, "auto_transcribe": False},
    ).json()
    src_id = ing["source"]["id"]

    c_good = client.post(
        "/api/campaigns",
        json={
            "title": "Reliable Creator Fund",
            "cpm_usd": 4.0,
            "total_budget_usd": 4000.0,
            "min_views_for_payout": 1000,
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "disclosure_required": False,
            "estimated_avg_views_per_clip": 5000,
            "approval_probability": 0.9,
        },
    ).json()

    c_flaky = client.post(
        "/api/campaigns",
        json={
            "title": "Flaky High Rejections",
            "cpm_usd": 5.0,
            "total_budget_usd": 4000.0,
            "min_views_for_payout": 1000,
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "disclosure_required": False,
            "estimated_avg_views_per_clip": 5000,
            "approval_probability": 0.9,
        },
    ).json()

    # Create + render two clips on separate social accounts
    clip1 = client.post(
        "/api/clips",
        json={
            "source_id": src_id,
            "campaign_id": c_good["id"],
            "title": "Main Account Approved Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 4.0,
            "social_account_label": "@main_youtube_in",
            "auto_render": False,
        },
    ).json()
    client.post(f"/api/clips/{clip1['id']}/render?async_job=false&quality=final")
    app1 = client.post(f"/api/clips/{clip1['id']}/approve", json={"approved_by": "ayesha", "review_notes": "ok"})
    assert app1.status_code == 200

    clip2 = client.post(
        "/api/clips",
        json={
            "source_id": src_id,
            "campaign_id": c_flaky["id"],
            "title": "Alt Account Rejected Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 4.0,
            "social_account_label": "@alt_reels_in",
            "auto_render": False,
        },
    ).json()
    client.post(f"/api/clips/{clip2['id']}/render?async_job=false&quality=final")
    client.post(f"/api/clips/{clip2['id']}/approve", json={"approved_by": "ayesha", "review_notes": "ok"})

    # Record submissions: clip1 paid, clip2 rejected externally with explicit rejection reason
    client.post(
        "/api/distribution/submissions",
        json={
            "clip_id": clip1["id"],
            "campaign_id": c_good["id"],
            "status": "approved",
            "submission_notes": "Approved clean",
        },
    )
    client.post(
        "/api/distribution/submissions",
        json={
            "clip_id": clip2["id"],
            "campaign_id": c_flaky["id"],
            "status": "rejected",
            "rejection_reason": "Brand logo obstructed subtitles",
        },
    )

    # Record real metrics incl. avg_watch_duration_sec, retention %, social accounts, and paid cash
    client.post(
        "/api/analytics/performance",
        json={
            "clip_id": clip1["id"],
            "platform": "youtube_shorts",
            "raw_views": 12000,
            "eligible_views": 10000,
            "avg_watch_pct": 84.5,
            "avg_watch_duration_sec": 19.2,
            "social_account_label": "@main_youtube_in",
            "creator_hours_override": 0.25,
        },
    )
    client.patch(
        f"/api/analytics/earnings/{clip1['id']}",
        json={"approved_usd": 40.0, "paid_usd": 40.0, "payout_status": "paid"},
    )
    client.post(
        "/api/analytics/performance",
        json={
            "clip_id": clip2["id"],
            "platform": "instagram_reels",
            "raw_views": 3000,
            "eligible_views": 0,
            "avg_watch_pct": 42.0,
            "avg_watch_duration_sec": 6.5,
            "social_account_label": "@alt_reels_in",
            "creator_hours_override": 0.25,
        },
    )

    # Seed Gemini API usage expense so Net After API is verified honestly
    ctx = client.app.state.ctx
    with ctx.db.session() as session:
        session.add(
            ApiUsageLog(
                provider="gemini",
                model="gemini-2.5-flash",
                operation="moment_detection_window",
                source_id=src_id,
                input_tokens=4000,
                output_tokens=800,
                estimated_cost_usd=0.25,
                cached=False,
            )
        )

    summary = client.get("/api/analytics/summary").json()
    totals = summary["totals"]
    assert totals["paid_usd"] == 40.0
    assert totals["api_expenses_usd"] == 0.25
    assert totals["net_after_api_usd"] == 39.75
    assert totals["processing_time_sec"] > 0.0
    assert totals["avg_watch_duration_sec"] == pytest.approx(12.85, abs=0.1)
    assert totals["avg_watch_pct"] == pytest.approx(63.3, abs=0.2)
    assert totals["submission_approval_rate_pct"] == 50.0

    # Profitability by social account & rejection reasons tracked accurately
    by_acct = {row["account_label"]: row for row in summary["by_social_account"]}
    assert by_acct["@main_youtube_in"]["paid_usd"] == 40.0
    assert by_acct["@main_youtube_in"]["net_revenue_per_hour_usd"] == 160.0
    assert by_acct["@alt_reels_in"]["paid_usd"] == 0.0
    assert summary["rejection_reasons"][0]["reason"] == "Brand logo obstructed subtitles"

    # Observed feedback loop recalibrates flaky campaign's approval probability & lowers its rank!
    fb = client.post("/api/analytics/apply-feedback").json()
    assert fb["campaigns_calibrated"] >= 1
    updated_flaky = client.get(f"/api/campaigns/{c_flaky['id']}").json()
    updated_good = client.get(f"/api/campaigns/{c_good['id']}").json()
    assert updated_flaky["approval_probability"] < 0.65
    assert updated_good["risk_adjusted_rev_per_hour_usd"] > updated_flaky["risk_adjusted_rev_per_hour_usd"]
