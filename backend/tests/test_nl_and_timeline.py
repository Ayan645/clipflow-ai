from __future__ import annotations

import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from clipflow.config import Settings
from clipflow.db.models import TranscriptSegment
from clipflow.main import create_app


def _make_clip_fixture(path: Path, duration_sec: float = 8.0) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=1280x720:rate=25:duration={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=320:sample_rate=44100:duration={duration_sec}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_nl_editing_preview_apply_guardrails_and_undo_redo(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        base_dir=Path(__file__).resolve().parents[2],
        allow_paid_gemini=False,
    )
    app = create_app(settings=settings, start_worker=False, use_keyring=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    ctx = app.state.ctx

    strict_camp = client.post(
        "/api/campaigns",
        json={
            "title": "Strict Unmodified Podcast",
            "brand_name": "CleanBrand",
            "platform": "instagram_reels",
            "content_category": "podcast",
            "cpm_usd": 3.5,
            "total_budget_usd": 500.0,
            "remaining_budget_usd": 500.0,
            "creator_allowed_countries": ["IN"],
            "audience_allowed_countries": ["IN"],
            "footage_rules": "Use only original uncut talk.",
            "editing_rules": "No effects, no film burn, preserve original.",
        },
    ).json()

    src_video = tmp_path / "nl_test.mp4"
    _make_clip_fixture(src_video, duration_sec=8.0)
    src = client.post(
        "/api/sources/ingest-local",
        json={
            "file_path": str(src_video),
            "permission_verified": True,
            "rights_holder": "NL Test",
            "license_reference": "fixture",
        },
    ).json()["source"]

    with ctx.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src["id"],
                segment_index=0,
                start_sec=0.2,
                end_sec=7.6,
                text="Wait until you hear the unbelievable truth behind this story!",
                words_json=json.dumps([
                    {"word": "Wait", "start": 0.2, "end": 0.6},
                    {"word": "until", "start": 0.7, "end": 1.1},
                    {"word": "you", "start": 1.2, "end": 1.5},
                    {"word": "hear", "start": 1.6, "end": 2.0},
                    {"word": "this", "start": 2.1, "end": 2.5},
                    {"word": "story!", "start": 4.5, "end": 5.2},
                ]),
            )
        )

    clip = client.post(
        "/api/clips",
        json={
            "source_id": src["id"],
            "title": "NL Test Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 7.5,
            "hook_text": "INITIAL HOOK",
            "auto_render": False,
        },
    ).json()
    cid = clip["id"]
    assert clip["can_undo"] is False

    # Unsupported instruction is cleanly refused and never claims execution
    bad = client.post(f"/api/clips/{cid}/nl-edit", json={"instruction": "Add 3D explosions and dinosaurs", "apply": True})
    assert bad.status_code == 200
    assert bad.json()["supported"] is False
    assert bad.json()["applied"] is False

    # Preview-only does NOT mutate clip
    prev = client.post(
        f"/api/clips/{cid}/nl-edit",
        json={"instruction": "Make the subtitles more cinematic", "apply": False},
    ).json()
    assert prev["supported"] is True and prev["applied"] is False
    assert client.get(f"/api/clips/{cid}").json()["can_undo"] is False

    # Apply cinematic command -> updates style + pushes undo history
    app1 = client.post(
        f"/api/clips/{cid}/nl-edit",
        json={"instruction": "Make the subtitles more cinematic", "apply": True},
    ).json()
    assert app1["applied"] is True
    assert app1["clip"]["style_overrides"]["subtitle_style"] == "cinematic_editorial"
    assert app1["clip"]["can_undo"] is True

    # Apply trim command + serif command + split-screen command + smaller captions
    app2 = client.post(
        f"/api/clips/{cid}/nl-edit",
        json={"instruction": "Remove the first 2 seconds", "apply": True},
    ).json()
    assert app2["clip"]["trim_start_sec"] == 2.0

    app3 = client.post(
        f"/api/clips/{cid}/nl-edit",
        json={"instruction": "Keep both podcast speakers visible", "apply": True},
    ).json()
    assert app3["clip"]["crop_mode"] == "split_screen"

    app4 = client.post(
        f"/api/clips/{cid}/nl-edit",
        json={"instruction": "Add a film burn before the punchline", "apply": True},
    ).json()
    assert app4["clip"]["style_overrides"]["effects"]["film_burn_intensity"] > 0.3
    assert len(app4["clip"]["style_overrides"]["effects"]["film_burn_times"]) >= 1

    # Undo back to split_screen / before film burn -> then Redo back forward
    u1 = client.post(f"/api/clips/{cid}/undo").json()
    assert u1["can_redo"] is True
    assert not u1["style_overrides"].get("effects", {}).get("film_burn_times")

    r1 = client.post(f"/api/clips/{cid}/redo").json()
    assert len(r1["style_overrides"]["effects"]["film_burn_times"]) >= 1

    # Campaign guardrail test: film burn under strict "No effects" campaign is suppressed & warned cleanly!
    strict_clip = client.post(
        "/api/clips",
        json={
            "source_id": src["id"],
            "campaign_id": strict_camp["id"],
            "title": "Strict Camp Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 7.0,
            "auto_render": False,
        },
    ).json()
    guarded = client.post(
        f"/api/clips/{strict_clip['id']}/nl-edit",
        json={"instruction": "Add a film burn before the punchline", "apply": True},
    ).json()
    assert guarded["supported"] is True
    assert guarded["applied"] is True
    assert len(guarded["warnings"]) >= 1
    assert guarded["clip"]["style_overrides"]["effects"]["film_burn_intensity"] == 0.0

    # Daily brief, honest account connection status, and separated earnings stages
    brief = client.get("/api/campaigns/daily-brief").json()
    assert brief["recommended_next"]["step_number"] >= 1
    assert brief["counts"]["pending_review"] >= 2

    acct = client.get("/api/distribution/account-status").json()
    assert len(acct["platforms"]) == 3
    assert all(p["connected"] is False and p["manual_export_ready"] is True for p in acct["platforms"])

    summary = client.get("/api/analytics/summary").json()
    for key in ("potential_usd", "submitted_usd", "approved_usd", "paid_usd"):
        assert key in summary["totals"]
