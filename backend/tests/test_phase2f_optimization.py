from __future__ import annotations

import os
from pathlib import Path
import time

from clipflow.config import Settings
from clipflow.core.hardware import detect_hardware
from clipflow.core.maintenance import cleanup_stale_staging_files, enforce_cache_quota


def test_cache_quota_enforcement_preserves_final_renders_and_transcripts(tmp_path: Path):
    s = Settings(data_dir=tmp_path / "quota_data", cache_max_gb=0.0001)  # ~100 KB quota
    s.ensure_directories()

    # Create protected assets (final clip MP4 + transcript JSON) + expendable cache assets
    final_mp4 = s.renders_dir / "clip_1.mp4"
    final_mp4.write_bytes(b"F" * 40_000)

    transcript_json = s.transcript_cache_dir / "abc_v3.json"
    transcript_json.write_bytes(b"T" * 20_000)

    old_draft = s.renders_dir / "clip_2_draft.mp4"
    old_draft.write_bytes(b"D" * 60_000)
    old_wav = s.audio_cache_dir / "abc.wav"
    old_wav.write_bytes(b"A" * 60_000)
    old_scene = s.scene_cache_dir / "abc.scenes.json"
    old_scene.write_bytes(b"S" * 10_000)

    orphan = s.renders_dir / ".clipflow-orphantemp"
    orphan.write_bytes(b"X" * 30_000)
    old_ts = time.time() - 7200
    os.utime(orphan, (old_ts, old_ts))

    t_res = cleanup_stale_staging_files(s, max_age_sec=3600.0)
    assert t_res["removed_files"] == 1
    assert not orphan.exists()

    q_res = enforce_cache_quota(s)
    assert q_res["deleted_files"] >= 2
    assert not old_draft.exists()
    assert not old_wav.exists()
    # Final MP4 and transcript JSON MUST NEVER be pruned by cache quota
    assert final_mp4.exists()
    assert transcript_json.exists()


def test_runtime_settings_cache_quota_and_m1_concurrency_bounds(client):
    status = client.get("/api/system/status").json()
    hw = status["hardware"]
    if hw["total_ram_gb"] <= 9.5:
        assert hw["recommended_max_concurrent_jobs"] == 1
        assert hw["cv_analysis_width"] == 480
    assert status["settings"]["max_concurrent_jobs"] == 1

    upd = client.put(
        "/api/system/settings",
        json={"cache_max_gb": 3.5, "daily_api_spend_limit_usd": 1.25},
    )
    assert upd.status_code == 200
    assert upd.json()["cache_max_gb"] == 3.5
    assert upd.json()["daily_api_spend_limit_usd"] == 1.25

    enf = client.post("/api/system/cache/enforce-quota")
    assert enf.status_code == 200
    assert enf.json()["quota"]["quota_mb"] == 3584.0
