from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from clipflow.container import AppContainer
from clipflow.api.schemas import AutopilotProduceRequest, DetectMomentsRequest
from clipflow.config import Settings
from clipflow.db.models import BackgroundJob, Campaign, Clip, DistributionJob, TranscriptSegment
from clipflow.services.campaigns import extract_campaign_fields_from_html, parse_assisted_brief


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
        "URL: https://musubiclip.com/campaigns/podcast-qa | CPM: $2.50 | Fixed: $15 | "
        "Budget: $4000 | Min Views: 1000 | Creator Country: IN | Audience: GLOBAL | "
        "Platform: youtube_shorts | Hashtags: #PodcastClips"
    )
    parsed = parse_assisted_brief(brief, marketplace_name="content_rewards")
    assert parsed["title"] == "India Creator Podcast Clipping Test"
    assert parsed["marketplace_name"] == "musubi"
    assert parsed["campaign_url"] == "https://musubiclip.com/campaigns/podcast-qa"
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


def test_paid_gemini_disabled_by_default_requires_explicit_opt_in(container, sample_video_path: Path, monkeypatch):
    assert Settings().allow_paid_gemini is False
    assert DetectMomentsRequest().use_gemini is False
    assert AutopilotProduceRequest().use_gemini is False
    assert container.settings.allow_paid_gemini is False

    ing = container.ingestion.ingest_local_file(sample_video_path, title="OptIn Test", permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="How Indian creators avoid costly Gemini API calls by default.",
                words_json=json.dumps([
                    {"word": "How", "start": 0.1, "end": 0.6},
                    {"word": "Indian", "start": 0.6, "end": 1.2},
                    {"word": "creators", "start": 1.2, "end": 2.0},
                    {"word": "win.", "start": 2.0, "end": 2.8},
                ]),
            )
        )

    container.secrets.set_secret("gemini_api_key", "AIza-fake-optin-test-key")
    import google.genai as genai

    called = False

    class ForbiddenClient:
        def __init__(self, *a, **kw):
            nonlocal called
            called = True
            raise AssertionError("Gemini Client must never be constructed while allow_paid_gemini=False")

    orig_client = genai.Client
    monkeypatch.setattr(genai, "Client", ForbiddenClient)
    res = container.moments.detect_moments(src_id, max_candidates=2, use_gemini=True)
    assert called is False
    assert res["analysis_method"] == "local_heuristic"
    assert res["paid_gemini_blocked_opt_in_required"] is True
    genai.Client = orig_client


def test_autopilot_retry_reuses_manifest_without_duplicate_clips(container, sample_video_path: Path, monkeypatch):
    container.settings.user_country = "IN"
    container.settings.creator_country = "IN"
    camp = container.campaigns.create_campaign(
        {
            "title": "Retry Idempotency Campaign",
            "cpm_usd": 2.5,
            "total_budget_usd": 1000,
            "remaining_budget_usd": 1000,
            "min_clip_duration_sec": 2,
            "max_clip_duration_sec": 30,
            "disclosure_required": False,
            "creator_allowed_countries": ["IN"],
            "audience_allowed_countries": ["GLOBAL"],
        },
        creator_country="IN",
    )
    ing = container.ingestion.ingest_local_file(sample_video_path, title="Retry Vid", permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=6.8,
                text="First why creators struggle with hooks. Second how disciplined retries prevent duplicate renders.",
                words_json=json.dumps([
                    {"word": "First", "start": 0.2, "end": 0.6},
                    {"word": "hooks.", "start": 0.6, "end": 1.2},
                    {"word": "Second", "start": 3.5, "end": 4.2},
                    {"word": "retries.", "start": 4.2, "end": 5.0},
                ]),
            )
        )
        m1 = container.moments._analyze_local_heuristic
        assert callable(m1)

    # Seed two deterministic moments and attach a queued BackgroundJob
    from clipflow.db.models import MomentCandidate
    with container.db.session() as session:
        cand1 = MomentCandidate(
            source_id=src_id, campaign_id=camp["id"], start_sec=0.0, end_sec=3.0, duration_sec=3.0,
            category="hook", hook_line="First hooks.", suggested_title="Moment One", verbatim_transcript="First hooks.",
            standalone_score=85.0, retention_score=82.0, campaign_relevance_score=80.0, composite_score=82.5,
            analysis_method="local_heuristic", grounding_verified=True,
        )
        cand2 = MomentCandidate(
            source_id=src_id, campaign_id=camp["id"], start_sec=3.2, end_sec=6.5, duration_sec=3.3,
            category="story", hook_line="Second retries.", suggested_title="Moment Two", verbatim_transcript="Second retries.",
            standalone_score=80.0, retention_score=78.0, campaign_relevance_score=79.0, composite_score=79.1,
            analysis_method="local_heuristic", grounding_verified=True,
        )
        session.add_all([cand1, cand2])
        session.flush()
        mids = [cand1.id, cand2.id]
        bg = BackgroundJob(job_type="autopilot_produce", status="running", payload_json="{}")
        session.add(bg)
        session.flush()
        job_id = bg.id

    monkeypatch.setattr(
        container.moments,
        "detect_moments",
        lambda *_a, **_kw: {"analysis_method": "local_heuristic", "created_moment_ids": mids},
    )

    real_save = container.autopilot._save_job_manifest
    def interrupted_save(job_id, manifest, session):
        if manifest.get("completed_clips"):
            raise RuntimeError("Interrupted checkpoint")
        real_save(job_id, manifest, session)

    with monkeypatch.context() as patch:
        patch.setattr(container.autopilot, "_save_job_manifest", interrupted_save)
        with pytest.raises(RuntimeError, match="Interrupted checkpoint"):
            container.autopilot.run_production_pipeline(source_id=src_id, campaign_id=camp["id"],
                                                       top_n=2, use_gemini=False, job_id=job_id)
    assert container.review.list_clips(campaign_id=camp["id"]) == []

    real_render = container.editor.render_clip
    call_count = 0

    def flaky_render(cid: int, quality: str = "final", **kw):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise RuntimeError("Simulated mid-batch render failure on second clip")
        return real_render(cid, quality=quality, **kw)

    monkeypatch.setattr(container.editor, "render_clip", flaky_render)
    with pytest.raises(RuntimeError, match="Simulated mid-batch render failure"):
        container.autopilot.run_production_pipeline(
            source_id=src_id,
            campaign_id=camp["id"],
            top_n=2,
            preview_quality="draft",
            use_gemini=False,
            job_id=job_id,
        )

    # Restore working renderer and retry the SAME job_id -> must finish with exactly 2 clips total, not 3 or 4!
    monkeypatch.setattr(container.editor, "render_clip", real_render)
    retried = container.autopilot.run_production_pipeline(
        source_id=src_id,
        campaign_id=camp["id"],
        top_n=2,
        preview_quality="draft",
        use_gemini=False,
        job_id=job_id,
    )
    assert retried["clips_produced"] == 2
    assert retried["clips"][0]["reused_on_retry"] is True
    assert retried["clips"][1]["reused_on_retry"] is False
    all_clips = container.review.list_clips(campaign_id=camp["id"])
    assert len(all_clips) == 2


def test_clippingalpha_official_extraction_attribution_and_audience_geo_check(container):
    url = "https://clippingalpha.com/campaigns/9daily/golf-game-play-it-it"
    html = """
    <html><head><title>Golf Game Play It It by 9Daily, UGC, $2.20 per 1K | ClippingAlpha</title></head>
    <body>
    Platform: Content Rewards 9Daily Golf Game Play It It UGC campaign Post on TikTok, Instagram, YouTube
    Views count from Australia, New Zealand and South Africa CPM $2.20 $2.20 per 1K views AFTER 10% FEE $1.98
    $1,000 of $1,000 left Pay per clip at most $135 a clip MIN PAYOUT $2.20 no ad disclosure
    </body></html>
    """
    fields = extract_campaign_fields_from_html(url, html)
    assert fields["cpm_usd"] == 2.2
    assert fields["platform_fee_pct"] == 10.0
    assert fields["remaining_budget_usd"] == 1000.0
    assert fields["total_budget_usd"] == 1000.0
    assert fields["max_payout_per_clip_usd"] == 135.0
    assert fields["min_views_for_payout"] == 1000
    assert fields["audience_allowed_countries"] == ["AU", "NZ", "ZA"]
    assert fields["marketplace_name"] == "content_rewards"

    created = container.campaigns.create_campaign(fields, creator_country="IN", audience_country="GLOBAL")
    assert "ClippingAlpha" in (created.get("data_attribution") or "")
    # Creator is IN and audience_country is GLOBAL -> AU/NZ/ZA-only audience MUST NOT silently pass!
    assert created["audience_geo_restricted"] is True
    assert created["eligible_for_user"] is False

    # When runtime audience targets AU, India creator becomes eligible!
    aud_au = container.campaigns.get_campaign(created["id"], creator_country="IN", audience_country="AU")
    assert aud_au["eligible_for_user"] is True
    assert aud_au["audience_geo_restricted"] is False
