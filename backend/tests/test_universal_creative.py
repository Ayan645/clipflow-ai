import subprocess

import pytest

from clipflow.core.language import normalize_language
from clipflow.services.creative import classify_source
from clipflow.services.ingestion import probe_media
from clipflow.services.transcription import select_whisper_model


@pytest.mark.parametrize("hint", ["en", "English", "ENG", "en_US", "en-GB"])
def test_english_hints_pin_original_english(tmp_settings, hint):
    model, language, prompt = select_whisper_model(tmp_settings, "mlx_whisper", hint)
    assert (model, language, prompt) == (tmp_settings.english_whisper_model, "en", None)


def test_non_english_hints_keep_original_language(tmp_settings):
    assert normalize_language("spa-MX") == "es"
    _, language, _ = select_whisper_model(tmp_settings, "mlx_whisper", "spa-MX")
    assert language == "es"
    assert normalize_language("hi_en") == "hinglish"


def test_classification_resolves_ambiguous_titles_conservatively():
    assert classify_source("Gaming podcast", None)[0] == "unknown"
    assert classify_source("Gaming podcast", "podcast")[0] == "podcast"
    assert classify_source("Feature film: Chapter 1", None)[0] == "film"


def test_montage_excludes_source_gap_and_preserves_landscape(client, sample_video_path, tmp_path):
    response = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "title": "Feature film",
        "ownership_type": "owned_creator", "permission_verified": True,
    })
    assert response.status_code == 201, response.text
    body = response.json()
    source_id = body["source"]["id"]
    base = f"/api/sources/{source_id}"
    plan = client.post(f"{base}/creative-plan", json={
        "concept": "Blue opening and red ending",
        "shots": [
            {"start_sec": 0.5, "end_sec": 1.5, "reason": "Blue opening"},
            {"start_sec": 4.5, "end_sec": 5.5, "reason": "Red ending"},
        ],
    })
    assert plan.status_code == 200, plan.text
    timeline = plan.json()["timeline"]
    assert timeline["source_ranges"] == [[0.5, 1.5], [4.5, 5.5]]
    assert timeline["captions_override"] == []
    assert timeline["editorial_events"][1]["start"] == 1
    invalid = client.post(f"{base}/creative-render", json={
        "timeline": timeline | {"hook_text": "Unsupported overlay"}, "audio": "silence",
    })
    assert invalid.status_code == 422
    response = client.post(f"{base}/creative-render", json={"timeline": timeline, "audio": "silence"})
    assert response.status_code == 200, response.text[:1000]
    export = tmp_path / "test.mp4"
    export.write_bytes(response.content)
    probe = probe_media(export)
    assert (probe.width, probe.height, probe.has_audio) == (960, 540, False)
    assert probe.duration_sec == pytest.approx(2, abs=0.05)
    for time, expected in [(0.5, "blue"), (1.5, "red")]:
        red, _, blue = subprocess.check_output([
            "ffmpeg", "-v", "error", "-ss", str(time), "-i", str(export),
            "-frames:v", "1", "-vf", "scale=1:1,format=rgb24", "-f", "rawvideo", "-",
        ])
        assert (blue > red) == (expected == "blue")


def test_campaign_assets_stay_in_campaign_workflow(client, sample_video_path):
    response = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "ownership_type": "campaign_asset", "permission_verified": True,
    })
    assert response.status_code == 201, response.text
    source_id = response.json()["source"]["id"]
    response = client.post(f"/api/sources/{source_id}/creative-plan", json={
        "shots": [{"start_sec": 0.5, "end_sec": 1.5, "reason": "Opening"}],
    })
    assert response.status_code == 403
