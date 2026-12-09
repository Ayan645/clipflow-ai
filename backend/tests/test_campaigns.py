from __future__ import annotations

from datetime import datetime, timedelta, timezone
import httpx
import pytest

from clipflow.services.campaigns import extract_campaign_fields_from_html


def test_campaign_ranking_and_flags(container):
    past = datetime.now(timezone.utc) - timedelta(days=2)
    future = datetime.now(timezone.utc) + timedelta(days=10)

    # Low $/hr active campaign
    low = container.campaigns.create_campaign(
        {
            "title": "Low CPM Campaign",
            "cpm_usd": 1.0,
            "total_budget_usd": 1000,
            "remaining_budget_usd": 1000,
            "min_views_for_payout": 1000,
            "estimated_avg_views_per_clip": 4000,
            "estimated_minutes_per_clip": 30.0,  # $4 / 0.5h = $8/hr
            "expires_at": future,
        },
        user_country="US",
    )

    # High $/hr active campaign
    high = container.campaigns.create_campaign(
        {
            "title": "High CPM Campaign",
            "cpm_usd": 3.0,
            "total_budget_usd": 5000,
            "remaining_budget_usd": 4500,
            "min_views_for_payout": 1000,
            "platform_fee_pct": 10.0,
            "estimated_avg_views_per_clip": 10000,  # $30 * 0.9 = $27 / 0.25h = $108/hr
            "estimated_minutes_per_clip": 15.0,
            "expires_at": future,
        },
        user_country="US",
    )

    # Expired campaign
    expired = container.campaigns.create_campaign(
        {
            "title": "Expired Campaign",
            "cpm_usd": 5.0,
            "remaining_budget_usd": 1000,
            "expires_at": past,
        },
        user_country="US",
    )

    # Depleted campaign
    depleted = container.campaigns.create_campaign(
        {
            "title": "Depleted Campaign",
            "cpm_usd": 5.0,
            "total_budget_usd": 1000,
            "remaining_budget_usd": 0.0,
        },
        user_country="US",
    )

    # Geo-restricted campaign
    geo = container.campaigns.create_campaign(
        {
            "title": "UK Only Campaign",
            "cpm_usd": 4.0,
            "remaining_budget_usd": 1000,
            "allowed_countries": ["GB", "IE"],
        },
        user_country="US",
    )

    ranked = container.campaigns.list_campaigns(user_country="US", include_inactive=True)
    assert [c["id"] for c in ranked[:2]] == [high["id"], low["id"]]
    assert ranked[0]["est_revenue_per_hour_usd"] == 108.0
    assert ranked[1]["est_revenue_per_hour_usd"] == 8.0

    by_id = {c["id"]: c for c in ranked}
    assert by_id[expired["id"]]["is_expired"] is True
    assert "expired" in by_id[expired["id"]]["flags"]
    assert by_id[expired["id"]]["est_revenue_per_hour_usd"] == 0.0

    assert by_id[depleted["id"]]["is_depleted"] is True
    assert "depleted" in by_id[depleted["id"]]["flags"]

    assert by_id[geo["id"]]["geo_restricted"] is True
    assert "geo_restricted" in by_id[geo["id"]]["flags"]


def test_html_metadata_extraction_and_auth_refusal(container, monkeypatch):
    html = """
    <html><head>
      <title>Acme Podcast Clipping Bounty</title>
      <meta property="og:site_name" content="Acme Creators" />
      <meta property="og:description" content="Earn $2.50 / 1k views on YouTube Shorts. Budget: $5,000. Min views: 2,500. Use #AcmeClips" />
    </head><body><p>Earn $2.50/1k on Shorts! #AcmeClips #ad</p></body></html>
    """
    fields = extract_campaign_fields_from_html("https://example.com/bounty", html)
    assert fields["title"] == "Acme Podcast Clipping Bounty"
    assert fields["cpm_usd"] == 2.5
    assert fields["total_budget_usd"] == 5000.0
    assert fields["min_views_for_payout"] == 2500
    assert fields["platform"] == "youtube_shorts"
    assert "#AcmeClips" in fields["required_hashtags"]

    # Verify HTTP 403 authentication wall is refused cleanly without bypass
    def fake_get(self, url, **kwargs):
        req = httpx.Request("GET", url)
        return httpx.Response(403, request=req, text="Login required")

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    with pytest.raises(PermissionError, match="never bypasses authentication"):
        container.campaigns.import_from_url("https://private.example.com/campaigns")


def test_feed_sync_upsert(container):
    res1 = container.campaigns.sync_from_feed(
        items=[
            {
                "external_id": "ext-101",
                "title": "Partner Feed Deal",
                "cpm": 2.25,
                "budget": 3000,
                "remaining_budget_usd": 3000,
                "platform": "tiktok",
            }
        ]
    )
    assert res1["created"] == 1
    assert res1["updated"] == 0

    res2 = container.campaigns.sync_from_feed(
        items=[
            {
                "external_id": "ext-101",
                "title": "Partner Feed Deal Updated",
                "cpm": 2.25,
                "remaining_budget_usd": 1200,
            }
        ]
    )
    assert res2["created"] == 0
    assert res2["updated"] == 1
    c = container.campaigns.get_campaign(res1["synced_ids"][0])
    assert c["title"] == "Partner Feed Deal Updated"
    assert c["remaining_budget_usd"] == 1200.0
