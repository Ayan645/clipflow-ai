from __future__ import annotations

from pathlib import Path
import pytest

from clipflow.db.models import BackgroundJob


def test_ingestion_deduplication_and_audio_cache(container, sample_video_path: Path):
    res1 = container.ingestion.ingest_local_file(
        sample_video_path,
        title="Test Podcast",
        ownership_type="owned_creator",
        rights_holder="Host LLC",
        permission_verified=True,
    )
    assert res1["deduplicated"] is False
    src = res1["source"]
    assert src["width"] == 1280
    assert src["height"] == 720
    assert src["has_audio"] is True
    assert src["duration_sec"] >= 6.5

    # Second ingest of exact same bytes must deduplicate cleanly
    res2 = container.ingestion.ingest_local_file(sample_video_path, title="Duplicate Attempt")
    assert res2["deduplicated"] is True
    assert res2["source"]["id"] == src["id"]

    # Audio WAV extraction & cache reuse
    wav1 = container.ingestion.ensure_audio_cached(src["id"])
    assert wav1 is not None and wav1.exists()
    mtime1 = wav1.stat().st_mtime_ns
    wav2 = container.ingestion.ensure_audio_cached(src["id"])
    assert wav2 == wav1
    assert wav2.stat().st_mtime_ns == mtime1


def test_secret_store_encryption_and_masking(container):
    container.secrets.set_secret("gemini_api_key", "AIzaSySuperSecretTestKey9876")
    # Vault file on disk must never contain plaintext secret
    raw_vault = container.settings.vault_file.read_bytes()
    assert b"AIzaSySuperSecretTestKey9876" not in raw_vault
    assert container.secrets.get_secret("gemini_api_key") == "AIzaSySuperSecretTestKey9876"

    status = {row["key"]: row for row in container.secrets.list_status()}
    assert status["gemini_api_key"]["configured"] is True
    assert status["gemini_api_key"]["masked_preview"] == "AIza•••9876"

    container.secrets.delete_secret("gemini_api_key")
    assert container.secrets.get_secret("gemini_api_key") is None


def test_job_queue_retries_dead_letter_and_recovery(container):
    calls = {"n": 0}

    def flaky_handler(_job_id, payload, progress_cb):
        calls["n"] += 1
        progress_cb(50.0, "working")
        if calls["n"] < 2:
            raise RuntimeError("transient error")
        return {"ok": True, "echo": payload["x"]}

    container.queue.register_handler("flaky", flaky_handler)
    job = container.queue.enqueue("flaky", target_type="test", target_id=1, payload={"x": 42}, max_attempts=2)

    # First attempt fails and schedules retry
    assert container.queue.run_pending_once() is True
    j1 = container.queue.get_job(job.id)
    assert j1.status == "queued"
    assert j1.attempts == 1
    assert "transient error" in j1.error_message

    # Clear retry_after to run second attempt immediately in test
    with container.db.session() as session:
        db_j = session.get(BackgroundJob, job.id)
        db_j.retry_after = None

    assert container.queue.run_pending_once() is True
    j2 = container.queue.get_job(job.id)
    assert j2.status == "completed"
    assert j2.progress_pct == 100.0

    # Crash recovery of stale running job
    with container.db.session() as session:
        stale = BackgroundJob(job_type="flaky", status="running", attempts=1, max_attempts=3)
        session.add(stale)
        session.flush()
        stale_id = stale.id

    recovered = container.queue.recover_stale_jobs()
    assert recovered == 1
    assert container.queue.get_job(stale_id).status == "queued"
