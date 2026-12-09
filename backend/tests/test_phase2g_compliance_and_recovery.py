from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from clipflow.container import AppContainer
from clipflow.db.models import BackgroundJob, Campaign, Clip, DistributionJob, TranscriptSegment
from clipflow.services.campaigns import parse_assisted_brief


def _setup_approved_clip(container, sample_video_path: Path):
    camp = container.campaigns.create_campaign(
        {
            "title": "Phase 2G Compliance Guard Campaign",
            "cpm_usd": 3.0,
            "total_budget_usd": 1000,
            "remaining_budget_usd": 1000,
            "min_views_for_payout": 1000,
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
            "disclosure_required": False,
            "watermark_allowed": False,
            "music_policy": "original_audio_only",
            "creator_allowed_countries": ["IN"],
            "audience_allowed_countries": ["GLOBAL"],
        },
        creator_country="IN",
    )
    ing = container.ingestion.ingest_local_file(
        sample_video_path,
        title="2G Source",
        permission_verified=True,
    )
    src_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="Consistent creator habits beat viral luck.",
                words_json=json.dumps([
                    {"word": "Consistent", "start": 0.2, "end": 0.8},
                    {"word": "habits", "start": 0.8, "end": 1.3},
                    {"word": "beat", "start": 1.3, "end": 1.7},
                    {"word": "luck.", "start": 1.7, "end": 2.2},
                ]),
            )
        )
    clip = container.editor.create_clip_from_moment(
        source_id=src_id,
        campaign_id=camp["id"],
        trim_start_sec=0.0,
        trim_end_sec=5.5,
        title="2G Guard Clip",
        render_quality="draft",
    )
    return camp, src_id, clip


def test_submission_and_manual_url_gates_block_draft_unapproved_stale_and_expired(client, sample_video_path: Path):
    ctx = client.app.state.ctx
    # Fixture tmp_settings defaults to user_country='US'; verify India-only geo restriction & then configure IN.
    ctx.settings.user_country = "IN"
    ctx.settings.creator_country = "IN"
    camp, _src_id, clip = _setup_approved_clip(ctx, sample_video_path)
    cid = clip["id"]

    # 1. Draft preview render: submission creation and prepare_submissions MUST be rejected
    ctx.editor.render_clip(cid, quality="draft")
    resp_draft = client.post(
        "/api/distribution/submissions",
        json={"clip_id": cid, "campaign_id": camp["id"], "published_url": "https://youtube.com/shorts/draft1"},
    )
    assert resp_draft.status_code == 400
    assert "approved" in resp_draft.json()["detail"].lower()

    # 2. Final render still unapproved -> blocked by submission & prepare_submissions
    ctx.editor.render_clip(cid, quality="final")
    resp_unapproved = client.post(
        "/api/distribution/submissions",
        json={"clip_id": cid, "campaign_id": camp["id"]},
    )
    assert resp_unapproved.status_code == 400

    prep_unapproved = ctx.autopilot.execute_batch_clip_action(clip_ids=[cid], action="prepare_submissions")
    assert prep_unapproved["succeeded"] == 0
    assert prep_unapproved["failed"] == 1

    # 3. Approve clip with required attestations -> manual submission, prepare_submissions & distribution work
    appr = ctx.review.approve_clip(
        cid,
        creator_country="IN",
        audience_country="GLOBAL",
        attestations={"watermark_allowed": True, "music_policy": True},
    )
    assert appr["review_status"] == "approved"

    dist = ctx.distribution.create_distribution_job(
        clip_id=cid,
        platform="youtube_shorts",
        mode="manual_export",
    )
    ctx.distribution.execute_distribution_job(dist["id"])

    # 4. Invalidate clip by editing trim boundaries -> status resets to pending_review/draft;
    #    both record_manual_published_url and prepare_submissions MUST block it now!
    ctx.review.update_clip(cid, {"trim_end_sec": 5.0})
    rec_stale = client.post(
        f"/api/distribution/jobs/{dist['id']}/record-url",
        json={"published_url": "https://youtube.com/shorts/stale99"},
    )
    assert rec_stale.status_code == 400
    assert "approved" in rec_stale.json()["detail"].lower()

    prep_stale = ctx.autopilot.execute_batch_clip_action(clip_ids=[cid], action="prepare_submissions")
    assert prep_stale["succeeded"] == 0
    assert prep_stale["failed"] == 1

    # 5. Re-render final and re-approve; test expired campaign blocks prepare_submissions & record-url
    ctx.editor.render_clip(cid, quality="final")
    ctx.review.approve_clip(
        cid,
        creator_country="IN",
        audience_country="GLOBAL",
        attestations={"watermark_allowed": True, "music_policy": True},
    )

    # Create valid submission while campaign is active
    sub_resp = client.post(
        "/api/distribution/submissions",
        json={
            "clip_id": cid,
            "campaign_id": camp["id"],
            "published_url": "https://youtube.com/shorts/valid2g",
            "status": "submitted_awaiting_review",
        },
    )
    assert sub_resp.status_code == 201
    sub_id = sub_resp.json()["id"]

    # Blocked distribution job status cannot be marked published via record-url even for approved clip
    with ctx.db.session() as session:
        blocked_job = DistributionJob(
            clip_id=cid,
            campaign_id=camp["id"],
            platform="youtube_shorts",
            mode="official_api",
            status="blocked",
        )
        session.add(blocked_job)
        session.flush()
        blocked_job_id = blocked_job.id

    rec_blocked = client.post(
        f"/api/distribution/jobs/{blocked_job_id}/record-url",
        json={"published_url": "https://youtube.com/shorts/blocked99"},
    )
    assert rec_blocked.status_code == 400
    assert "blocked" in rec_blocked.json()["detail"].lower()

    # Prepare submissions with wrong runtime creator country (US on IN-only campaign) is ALSO blocked
    ctx.settings.user_country = "US"
    ctx.settings.creator_country = "US"
    geo_blocked = client.post(
        "/api/distribution/submissions",
        json={"clip_id": cid, "campaign_id": camp["id"]},
    )
    assert geo_blocked.status_code == 400
    assert "geo_restricted" in geo_blocked.json()["detail"].lower()
    ctx.settings.user_country = "IN"
    ctx.settings.creator_country = "IN"

    # Expire campaign and verify prepare_submissions + non-rejection submission advance fail,
    # while post-submission rejection recording still works honestly.
    with ctx.db.session() as session:
        c_row = session.get(Campaign, camp["id"])
        assert c_row is not None
        c_row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)

    prep_expired = ctx.autopilot.execute_batch_clip_action(clip_ids=[cid], action="prepare_submissions")
    assert prep_expired["succeeded"] == 0
    assert "compliance" in prep_expired["results"][0]["error"].lower()

    adv_expired = client.patch(
        f"/api/distribution/submissions/{sub_id}",
        json={"status": "approved_by_campaign"},
    )
    assert adv_expired.status_code == 400

    rej_ok = client.patch(
        f"/api/distribution/submissions/{sub_id}",
        json={"status": "rejected", "rejection_reason": "Brand budget closed early"},
    )
    assert rej_ok.status_code == 200
    assert rej_ok.json()["status"] == "rejected"
    assert rej_ok.json()["rejection_reason"] == "Brand budget closed early"


def test_prepare_submissions_blocks_missing_rendered_file_even_if_approved(container, sample_video_path: Path):
    camp, _src_id, clip = _setup_approved_clip(container, sample_video_path)
    cid = clip["id"]
    rendered = container.editor.render_clip(cid, quality="final")
    container.review.approve_clip(
        cid,
        creator_country="IN",
        audience_country="GLOBAL",
        attestations={"watermark_allowed": True, "music_policy": True},
    )
    Path(rendered["output_video_path"]).unlink(missing_ok=True)

    res = container.autopilot.execute_batch_clip_action(clip_ids=[cid], action="prepare_submissions")
    assert res["succeeded"] == 0
    assert res["failed"] == 1


def test_crash_recovery_and_persistence_across_container_restart(tmp_settings, sample_video_path: Path):
    tmp_settings.user_country = "IN"
    tmp_settings.creator_country = "IN"
    c1 = AppContainer(settings=tmp_settings, use_keyring=False)
    camp, _src_id, clip = _setup_approved_clip(c1, sample_video_path)
    cid = clip["id"]
    c1.editor.render_clip(cid, quality="final")
    c1.review.approve_clip(
        cid,
        creator_country="IN",
        audience_country="GLOBAL",
        attestations={"watermark_allowed": True, "music_policy": True},
    )

    # Simulate an unclean crash while a second render job, publishing distribution job,
    # and running background queue task were in-flight
    with c1.db.session() as session:
        clip_row = session.get(Clip, cid)
        assert clip_row is not None
        clip_row.render_status = "rendering"

        dist_row = DistributionJob(
            clip_id=cid,
            campaign_id=camp["id"],
            platform="youtube_shorts",
            mode="official_api",
            status="publishing",
        )
        session.add(dist_row)

        bg_job = BackgroundJob(
            job_type="noop_recovery_test",
            status="running",
            attempts=1,
            max_attempts=3,
        )
        session.add(bg_job)
        session.flush()
        dist_id = dist_row.id
        bg_id = bg_job.id
    c1.db.dispose()

    # Restart container against the exact same SQLite DB (register handler before start so
    # recovered job can be inspected AND re-executed cleanly without race)
    c2 = AppContainer(settings=tmp_settings, use_keyring=False)
    c2.queue.register_handler("noop_recovery_test", lambda *_a: {"recovered_and_completed": True})
    assert c2.queue.recover_stale_jobs() == 1
    with c2.db.session() as session:
        bg_pre = session.get(BackgroundJob, bg_id)
        assert bg_pre is not None
        assert bg_pre.status == "queued"
        assert bg_pre.stage == "recovered_after_restart"

    c2.start()
    try:
        # Wait briefly for worker to finish the recovered job
        import time
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with c2.db.session() as session:
                b = session.get(BackgroundJob, bg_id)
                if b and b.status == "completed":
                    break
            time.sleep(0.05)

        with c2.db.session() as session:
            persisted_camp = session.get(Campaign, camp["id"])
            recovered_clip = session.get(Clip, cid)
            recovered_dist = session.get(DistributionJob, dist_id)
            recovered_bg = session.get(BackgroundJob, bg_id)

            assert persisted_camp is not None and persisted_camp.title == camp["title"]
            assert recovered_clip is not None
            assert recovered_clip.render_status == "failed"
            assert recovered_clip.review_status == "pending_review"
            assert recovered_clip.approved_by is None
            assert recovered_dist is not None
            assert recovered_dist.status == "needs_confirmation"
            assert recovered_bg is not None
            assert recovered_bg.status == "completed"
    finally:
        c2.shutdown()


def test_assisted_brief_parser_extracts_labeled_pipe_and_inr_fields():
    brief = (
        "Title: India Creator Podcast Clipping Test | Marketplace: Musubi | "
        "URL: https://musubi.in/campaigns/podcast-qa | CPM: $2.50 | Fixed: $15 | "
        "Budget: $4000 | Min Views: 1000 | Creator Country: IN | Audience: GLOBAL | "
        "Platform: youtube_shorts | Hashtags: #PodcastClips"
    )
    parsed = parse_assisted_brief(brief, marketplace_name="content_rewards")
    assert parsed["title"] == "India Creator Podcast Clipping Test"
    assert parsed["marketplace_name"] == "musubi"
    assert parsed["campaign_url"] == "https://musubi.in/campaigns/podcast-qa"
    assert parsed["cpm_usd"] == 2.50
    assert parsed["fixed_pay_usd"] == 15.0
    assert parsed["remaining_budget_usd"] == 4000.0
    assert parsed["min_views_for_payout"] == 1000
    assert parsed["creator_allowed_countries"] == ["IN"]
    assert parsed["audience_allowed_countries"] == ["GLOBAL"]
    assert parsed["platform"] == "youtube_shorts"
    assert "#PodcastClips" in parsed["required_hashtags"]
    assert "cpm_usd" not in parsed["unverified_fields"]
    assert "creator_country_eligibility" not in parsed["unverified_fields"]

    inr_brief = "Musubi UPI Clipping | CPM: Rs. 210 | Pool: $2,500 | Creator Country: IN | #ad"
    inr_parsed = parse_assisted_brief(inr_brief)
    assert inr_parsed["cpm_usd"] == 2.5
    assert inr_parsed["disclosure_required"] is True
    assert "inr_to_usd_exchange_rate" in inr_parsed["unverified_fields"]
