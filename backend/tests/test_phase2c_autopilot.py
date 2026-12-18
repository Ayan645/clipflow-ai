from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest

from clipflow.services.campaigns import parse_assisted_brief


def test_multi_factor_risk_adjusted_campaign_ranking(container):
    # High nominal CPM but poor approval odds, high difficulty, tiny remaining budget
    risky = container.campaigns.create_campaign(
        {
            "title": "Risky Nominal High CPM",
            "marketplace_name": "vyro",
            "cpm_usd": 6.0,
            "platform_fee_pct": 20.0,
            "total_budget_usd": 100.0,
            "remaining_budget_usd": 12.0,  # Low budget runway relative to clip payout
            "min_views_for_payout": 5000,
            "estimated_avg_views_per_clip": 5500,  # Tight margin
            "estimated_minutes_per_clip": 20.0,
            "approval_probability": 0.35,
            "production_difficulty": "high",
            "unverified_fields": ["music_policy"],
        },
        creator_country="IN",
    )

    # Steady medium CPM + $8 fixed pay + high approval + low difficulty + healthy pool
    reliable = container.campaigns.create_campaign(
        {
            "title": "Reliable Fixed+CPM India Fit",
            "marketplace_name": "musubi",
            "cpm_usd": 2.5,
            "fixed_pay_usd": 8.0,
            "platform_fee_pct": 5.0,
            "total_budget_usd": 3000.0,
            "remaining_budget_usd": 2800.0,
            "min_views_for_payout": 1000,
            "estimated_avg_views_per_clip": 8000,
            "estimated_minutes_per_clip": 15.0,
            "approval_probability": 0.95,
            "production_difficulty": "low",
        },
        creator_country="IN",
    )

    ranked = container.campaigns.list_campaigns(creator_country="IN")
    assert [c["id"] for c in ranked[:2]] == [reliable["id"], risky["id"]]
    assert ranked[0]["risk_adjusted_rev_per_hour_usd"] > ranked[1]["risk_adjusted_rev_per_hour_usd"]
    assert ranked[0]["net_cpm_usd"] == pytest.approx(2.375, abs=0.01)
    assert ranked[1]["budget_health"] == "low_budget"


def test_submission_deadline_marks_expired(container):
    past_deadline = datetime.now(timezone.utc) - timedelta(hours=4)
    c = container.campaigns.create_campaign(
        {
            "title": "Passed Submission Deadline",
            "cpm_usd": 3.0,
            "remaining_budget_usd": 1000.0,
            "submission_deadline": past_deadline,
        },
        creator_country="IN",
    )
    assert c["is_deadline_passed"] is True
    assert c["is_expired"] is True
    assert c["eligible_for_user"] is False
    assert "deadline_passed" in c["flags"]


def test_assisted_brief_parser_and_daily_opportunities_api(client):
    musubi_brief = """
    Musubi India Podcast Rewards — Tech Creators
    Earn ₹210 per 1k views on YouTube Shorts! Remaining pool: $2,500.
    Min views: 2,000. Clip duration 25-55 seconds. Indian creators only (UPI payout).
    Include #TechPodcast #ad and mention @MusubiOfficial.
    Source asset: https://assets.example.com/podcast_ep9.mp4
    """
    parsed = parse_assisted_brief(musubi_brief, marketplace_name="musubi")
    assert parsed["platform"] == "youtube_shorts"
    assert parsed["cpm_usd"] == pytest.approx(2.5, abs=0.01)
    assert parsed["creator_allowed_countries"] == ["IN"]
    assert "inr_to_usd_exchange_rate" in parsed["unverified_fields"]
    assert "#TechPodcast" in parsed["required_hashtags"]
    assert "@MusubiOfficial" in parsed["required_mentions"]
    assert parsed["min_clip_duration_sec"] == 25
    assert parsed["max_clip_duration_sec"] == 55

    client.put("/api/system/settings", json={"creator_country": "IN", "audience_country": "GLOBAL"})

    r1 = client.post(
        "/api/campaigns/import-assisted",
        json={"marketplace_name": "musubi", "brief_text": musubi_brief},
    )
    assert r1.status_code == 201

    # Import a US-creators-only Content Rewards brief (must be blocked for default India creator)
    r2 = client.post(
        "/api/campaigns/import-assisted",
        json={
            "marketplace_name": "content_rewards",
            "brief_text": "US Creators Only Bounty: $5 / 1k views on TikTok. Budget: $5,000. No background music.",
        },
    )
    assert r2.status_code == 201
    assert r2.json()["creator_geo_restricted"] is True

    # Daily opportunities with eligible_only=True must return the India-eligible campaign & exclude US-only
    opps = client.get("/api/campaigns/opportunities?eligible_only=true&marketplace=musubi").json()
    assert len(opps) == 1
    assert opps[0]["marketplace_name"] == "musubi"
    assert len(opps[0]["action_items"]) >= 1

    # hide_unverified=True excludes campaigns that still have unverified extracted fields
    opps_verified = client.get("/api/campaigns/opportunities?eligible_only=true&hide_unverified=true").json()
    assert len(opps_verified) == 0


def test_open_market_index_sync_items(client):
    res = client.post(
        "/api/campaigns/sync-open-index",
        json={
            "items": [
                {
                    "id": "ca_idx_101",
                    "title": "Finance Clips Q4",
                    "brand_name": "AlphaShow",
                    "marketplace": "content_rewards",
                    "platform": "instagram_reels",
                    "cpm_usd": 3.2,
                    "budget_usd": 6000,
                    "min_views": 3000,
                    "creator_allowed_countries": ["GLOBAL"],
                }
            ]
        },
    )
    assert res.status_code == 200
    assert res.json()["created"] == 1
    opps = client.get("/api/campaigns/opportunities?eligible_only=true&search=AlphaShow").json()
    assert len(opps) == 1
    assert opps[0]["marketplace_name"] == "content_rewards"
    assert "music_policy" in opps[0]["unverified_fields"]
