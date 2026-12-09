from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
import json
import wave

import pytest

from clipflow.db.models import BackgroundJob, Clip, DistributionJob
from clipflow.services.review import _fmt_srt_time
from clipflow.services.moments import verify_quote_grounding


def test_campaign_terms_and_default_budget(client):
    campaign = client.post("/api/campaigns", json={
        "title": "Future campaign", "total_budget_usd": 180,
        "starts_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    }).json()
    assert campaign["remaining_budget_usd"] == 180
    assert campaign["eligible_for_user"] is False
    assert "not_started" in campaign["flags"]
    assert client.patch(f"/api/campaigns/{campaign['id']}", json={"platform_fee_pct": -10}).status_code == 422


def test_invalid_upload_does_not_leave_a_managed_file(client):
    r = client.post("/api/sources/upload", files={"file": ("broken.mp4", b"invalid")})
    assert r.status_code == 400
    assert not list(client.app.state.ctx.settings.sources_dir.iterdir())
    assert client.get("/api/sources").json() == []


def test_feed_token_destination_and_browser_origin(client):
    service = client.app.state.ctx.campaigns
    with pytest.raises(ValueError, match="exact HTTPS feed"):
        service.sync_from_feed(feed_url="https://example.invalid/feed", api_key="fixture-token")
    r = client.post("/api/campaigns", headers={"Origin": "https://example.invalid"}, json={"title": "fixture"})
    assert r.status_code == 403
    assert client.get("/api/campaigns").json() == []


def test_simultaneous_ingest_and_job_dedup(container, sample_video_path):
    def ingest(_):
        return container.ingestion.ingest_local_file(sample_video_path)["source"]["id"]
    def enqueue(source_id):
        return container.queue.enqueue("ingest_transcribe", "source", source_id, {"source_id": source_id}).id
    with ThreadPoolExecutor(4) as pool:
        sources = list(pool.map(ingest, range(6)))
        jobs = list(pool.map(enqueue, sources))
    assert len(set(sources)) == len(set(jobs)) == 1


def test_worker_survives_unreadable_job_and_recovers_next(container):
    container.queue.register_handler("fixture", lambda *args: {})
    broken = container.queue.enqueue("fixture", max_attempts=1)
    good = container.queue.enqueue("fixture")
    with container.db.session() as db:
        db.get(BackgroundJob, broken.id).payload_json = "incomplete"
    assert container.queue.run_pending_once()
    assert container.queue.get_job(broken.id).status == "dead_letter"
    assert container.queue.run_pending_once()
    assert container.queue.get_job(good.id).status == "completed"


@pytest.fixture
def rendered_fixture(container, sample_video_path):
    # Seed render metadata to isolate state-machine tests. Real encodes have separate coverage.
    source = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)["source"]
    campaign = container.campaigns.create_campaign({
        "title": "Fixture", "remaining_budget_usd": 100, "cpm_usd": 2,
        "min_clip_duration_sec": 3, "max_clip_duration_sec": 60,
    })
    clip = container.editor.create_clip_from_moment(source_id=source["id"], campaign_id=campaign["id"])
    with container.db.session() as db:
        row = db.get(Clip, clip["id"])
        row.output_video_path = str(sample_video_path)
        row.render_status = "rendered"
        row.rendered_width, row.rendered_height = 1080, 1920
        row.rendered_duration_sec = 7
        row.captions_override_json = json.dumps([{"start": 0, "end": 1, "word": "old"}])
    container.review.approve_clip(clip["id"])
    return clip["id"], source["id"], campaign["id"]


def test_timeline_change_invalidates_render_and_captions(container, rendered_fixture):
    cid, _, _ = rendered_fixture
    container.review.update_clip(cid, {"trim_start_sec": 2})
    row = container.review.get_clip_detail(cid)
    assert row["review_status"] == "pending_review"
    assert row["render_status"] == "draft"
    assert row["captions_override"] is None
    with pytest.raises(ValueError, match="not been rendered"):
        container.review.approve_clip(cid)


def test_schedule_revalidates_later_rights_change(container, rendered_fixture):
    cid, sid, _ = rendered_fixture
    job = container.distribution.create_distribution_job(
        clip_id=cid, platform="manual_export", scheduled_for=datetime.now(timezone.utc),
    )
    container.ingestion.update_permissions(sid, {"permission_verified": False})
    container.distribution.process_due_scheduled_jobs()
    with container.db.session() as db:
        assert db.get(DistributionJob, job["id"]).status == "blocked"


def test_publish_claim_allows_one_provider_call(container, rendered_fixture, monkeypatch):
    cid, _, _ = rendered_fixture
    entered, finish = Event(), Event()
    calls = []
    def fake_upload(*args):
        calls.append(1)
        entered.set()
        assert finish.wait(10)
        return "fixture-async-id", None
    monkeypatch.setattr(container.distribution, "_upload_tiktok_v2", fake_upload)
    job = container.distribution.create_distribution_job(clip_id=cid, platform="tiktok", mode="official_api",
                                                        scheduled_for=datetime.now(timezone.utc))
    execute = container.distribution.execute_distribution_job
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(execute, job["id"])
        try:
            assert entered.wait(10)
            with pytest.raises(ValueError, match="replay"):
                execute(job["id"])
        finally:
            finish.set()
        assert first.result()["status"] == "processing"
    assert execute(job["id"])["published_at"] is None
    assert calls == [1]
    assert not container.distribution.list_submissions()


def test_platform_snapshots_and_cash_received(container, rendered_fixture):
    cid, _, _ = rendered_fixture
    for platform, views in [("youtube_shorts", 1100), ("tiktok", 2000), ("youtube_shorts", 1500)]:
        x = container.analytics.record_performance(clip_id=cid, raw_views=views, eligible_views=views, platform=platform)
    assert x["earnings"]["eligible_views_snapshot"] == 3500
    assert x["earnings"]["net_estimated_usd"] == 7
    container.analytics.update_earnings_payout(cid, approved_usd=7)
    assert container.analytics.get_summary()["totals"]["realized_usd"] == 0


def test_render_error_state_and_cleanup(container, rendered_fixture, monkeypatch):
    cid, _, _ = rendered_fixture
    def fail_tracking(*args, **kwargs):
        raise RuntimeError("fixture detector failure")
    monkeypatch.setattr("clipflow.services.editor.analyze_active_speaker_centers", fail_tracking)
    with pytest.raises(RuntimeError, match="fixture detector failure"):
        container.editor.render_clip(cid)
    row = container.review.get_clip_detail(cid)
    assert row["render_status"] == "failed" and row["review_status"] == "pending_review"
    assert "fixture detector failure" in row["render_error"]


def test_word_order_and_subtitle_rollover():
    assert not verify_quote_grounding("we never said that", "we said that never happened")
    assert _fmt_srt_time(59.9999) == "00:01:00,000"


def test_long_audio_skips_empty_chunks_and_offsets_words(container, tmp_path, monkeypatch):
    path = tmp_path / "long.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setparams((1, 2, 16000, 0, "NONE", ""))
        wf.writeframes(bytes(16000 * 2 * 245))
        wf.writeframes(b"\x01\x00" * 16000)
    calls = []
    def fake_infer(path, model, backend):
        with wave.open(str(path), "rb") as wf:
            calls.append(wf.getnframes() / wf.getframerate())
        return {"language": "en", "segments": [{"start_sec": 0.25, "end_sec": 1.25,
                "text": "fixture", "words": [{"word": "fixture", "start": 0.25, "end": 1.25}]}]}
    monkeypatch.setattr(container.transcription, "_infer", fake_infer)
    segs = container.transcription._transcribe_wav(path, "fixture", "fixture")["segments"]
    assert calls == [1.25]
    assert segs[0]["words"][0]["start"] == 245
    assert not list(tmp_path.glob(".clipflow-*"))


def test_per_frame_face_fallback(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from mediapipe.tasks.python import vision
    from clipflow.services import editor

    video = tmp_path / "off_center.mp4"
    face = Path(__file__).parent / "fixtures" / "astronaut.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", str(face),
                    "-t", "1", "-vf", "pad=640:360:24:60", "-pix_fmt", "yuv420p", str(video)], check=True)
    # MediaPipe is initialized but returns no landmarks. Haar and decoding are real.
    missed = SimpleNamespace(detect=lambda image: SimpleNamespace(face_landmarks=[]), close=lambda: None)
    monkeypatch.setattr(editor, "_ensure_mediapipe_model", lambda *a, **kw: face)
    monkeypatch.setattr(vision.FaceLandmarker, "create_from_options", lambda options: missed)
    centers, _ = editor.analyze_active_speaker_centers(video, [editor.KeepSegment(0, 1, 0, 1)], [], tmp_path)
    assert 0.16 < centers[0] < 0.25


def test_delayed_short_audio_keeps_source_clock(container, tmp_path):
    import subprocess
    import numpy as np

    path = tmp_path / "delayed.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=24:d=4",
                    "-itsoffset", "1", "-f", "lavfi", "-i", "sine=frequency=440:d=1",
                    "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    sid = container.ingestion.ingest_local_file(path)["source"]["id"]
    clip = container.editor.create_clip_from_moment(source_id=sid)
    container.review.update_clip(clip["id"], {"crop_mode": "center"})
    result = container.editor.render_clip(clip["id"])
    assert abs(result["duration_sec"] - 4) < .05
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", result["output_video_path"],
                                   "-vn", "-ac", "1", "-ar", "8000", "-f", "f32le", "-"])
    samples = np.frombuffer(raw, dtype="<f4")
    assert np.max(np.abs(samples[:6000])) < .005
    assert np.max(np.abs(samples[9000:14000])) > .03
    assert np.max(np.abs(samples[20000:])) < .005


def test_fixed_pay_in_performance_estimate(container, rendered_fixture):
    cid, _, campaign_id = rendered_fixture
    container.campaigns.update_campaign(campaign_id, {"fixed_pay_usd": 10, "platform_fee_pct": 10})
    for views, expected in [(0, 9), (2000, 12.6)]:
        result = container.analytics.record_performance(clip_id=cid, platform="manual",
                                                       raw_views=views, eligible_views=views)
        assert result["earnings"]["net_estimated_usd"] == expected
        assert result["earnings"]["paid_usd"] == 0


def test_autopilot_checks_ledger_before_analysis(container, rendered_fixture):
    _, sid, campaign_id = rendered_fixture
    container.ingestion.update_permissions(sid, {"allowed_campaign_ids": [campaign_id]})
    with pytest.raises(PermissionError, match="does not cover"):
        container.autopilot.run_production_pipeline(source_id=sid, use_gemini=False)


def test_autopilot_ignores_old_moments(client, sample_video_path, monkeypatch):
    ctx = client.app.state.ctx
    sid = ctx.ingestion.ingest_local_file(sample_video_path, permission_verified=True)["source"]["id"]
    monkeypatch.setattr(ctx.transcription, "transcribe_source", lambda *a, **kw: {})
    monkeypatch.setattr(ctx.moments, "detect_moments", lambda *a, **kw: {"created_moment_ids": []})
    monkeypatch.setattr(ctx.moments, "list_moments", lambda **kw: [{"id": 99, "campaign_id": None}])
    with pytest.raises(ValueError, match="No clip-worthy"):
        ctx.autopilot.run_production_pipeline(source_id=sid, use_gemini=False)
