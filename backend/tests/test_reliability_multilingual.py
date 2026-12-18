from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from clipflow.core.browser_graphics import inspect_graphics_environment
from clipflow.core.language import detect_script_profile
from clipflow.db.models import MomentCandidate, SourceMedia, TranscriptSegment
from clipflow.services.transcription import (
    HINGLISH_PROMPT,
    assess_transcript_reliability,
    filter_hallucinated_segments,
)


def _mux_tagged_mp4(path: Path, audio_lang_tag: str = "eng") -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=#1e293b:s=640x360:r=24:d=2.5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=2.5",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        f"-metadata:s:a:0",
        f"language={audio_lang_tag}",
        "-shortest",
        str(path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def test_container_eng_tag_does_not_force_english_model(container, tmp_path: Path, monkeypatch):
    video = tmp_path / "hindi_tagged_eng.mp4"
    _mux_tagged_mp4(video, audio_lang_tag="eng")

    ing = container.ingestion.ingest_local_file(
        video,
        title="Hindi With Bad Eng Tag",
        permission_verified=True,
    )
    src = ing["source"]
    assert src["container_language_hint"] == "eng"
    assert src["language_hint"] is None

    seen_calls: list[dict[str, object]] = []
    # Force unmocked _infer marker check bypass by testing explicit container tag separation
    # via _transcribe_wav interception while allowing acoustic probe hook check:
    def fake_probe(wav_path, model_name):
        return {
            "detected_language": "hi",
            "resolved_hint": "hi",
            "language_confidence": 0.91,
            "reliable": True,
            "reason": None,
            "code_switched": False,
            "windows": [{"start_sec": 0.0, "end_sec": 2.5, "top_language": "hi", "top_prob": 0.91}],
        }

    def fake_transcribe_wav(wav_path, model_used, backend, *, language=None, initial_prompt=None, checkpoint_dir=None, force=False):
        seen_calls.append(
            {
                "model_used": model_used,
                "backend": backend,
                "language": language,
                "initial_prompt": initial_prompt,
            }
        )
        return {
            "language": language or "hi",
            "segments": [
                {
                    "segment_index": 0,
                    "start_sec": 0.1,
                    "end_sec": 1.8,
                    "text": "बीस साल से एक शिकार की तलाश",
                    "avg_logprob": -0.42,
                    "no_speech_prob": 0.05,
                    "compression_ratio": 1.35,
                    "words": [
                        {"word": "बीस", "start": 0.1, "end": 0.5, "probability": 0.88},
                        {"word": "साल", "start": 0.5, "end": 0.9, "probability": 0.91},
                        {"word": "से", "start": 0.9, "end": 1.2, "probability": 0.90},
                        {"word": "शिकार", "start": 1.2, "end": 1.8, "probability": 0.86},
                    ],
                }
            ],
        }

    monkeypatch.setattr(container.transcription, "_probe_spoken_language_mlx", fake_probe)
    monkeypatch.setattr(container.transcription, "_transcribe_wav", fake_transcribe_wav)

    res = container.transcription.transcribe_source(src["id"])
    assert len(seen_calls) == 1
    assert ".en" not in str(seen_calls[0]["model_used"])
    assert seen_calls[0]["model_used"] == container.settings.whisper_model
    assert res["language"] == "hi"
    assert res["container_language_hint"] == "eng"
    assert res["transcription_reliability"] == "reliable"
    assert res["reliability"]["container_language_conflict"] is True
    assert res["diagnostics"]["translation_applied"] is False
    assert res["diagnostics"]["generated_copy_allowed"] is True
    assert res["diagnostics"]["audio_track"]["container_language_raw"] == "eng"


def test_explicit_english_hint_still_uses_english_model(container, tmp_path: Path, monkeypatch):
    video = tmp_path / "english_explicit.mp4"
    _mux_tagged_mp4(video, audio_lang_tag="und")
    src = container.ingestion.ingest_local_file(video, permission_verified=True)["source"]

    captured: list[dict[str, object]] = []

    def fake_transcribe_wav(wav_path, model_used, backend, *, language=None, initial_prompt=None, checkpoint_dir=None, force=False):
        captured.append({"model_used": model_used, "language": language})
        return {
            "language": "en",
            "segments": [
                {
                    "segment_index": 0,
                    "start_sec": 0.1,
                    "end_sec": 1.9,
                    "text": "Clean explicit English speech.",
                    "avg_logprob": -0.3,
                    "no_speech_prob": 0.04,
                    "compression_ratio": 1.2,
                    "words": [
                        {"word": "Clean", "start": 0.1, "end": 0.6, "probability": 0.95},
                        {"word": "explicit", "start": 0.6, "end": 1.2, "probability": 0.92},
                        {"word": "English", "start": 1.2, "end": 1.6, "probability": 0.97},
                        {"word": "speech.", "start": 1.6, "end": 1.9, "probability": 0.94},
                    ],
                }
            ],
        }

    monkeypatch.setattr(container.transcription, "_transcribe_wav", fake_transcribe_wav)
    res = container.transcription.transcribe_source(src["id"], language_hint="en")
    assert ".en" in str(captured[0]["model_used"])
    assert captured[0]["language"] == "en"
    assert res["language"] == "en"
    assert res["transcription_reliability"] == "reliable"


def test_hallucination_filtering_and_unreliable_transcript_guard(container, tmp_path: Path, monkeypatch):
    raw_segs = [
        {"segment_index": 0, "start_sec": 0.0, "end_sec": 2.0, "text": "[Music]", "avg_logprob": -0.4, "no_speech_prob": 0.85, "compression_ratio": 1.0, "words": []},
        {"segment_index": 1, "start_sec": 2.0, "end_sec": 3.0, "text": "बुपुधबुधबुधबुधबुधबुधबुधबुधबुधबुधबुधबुध", "avg_logprob": -0.18, "no_speech_prob": 0.37, "compression_ratio": 10.8, "words": []},
        {"segment_index": 2, "start_sec": 3.0, "end_sec": 5.0, "text": "Thank you for watching!", "avg_logprob": -0.92, "no_speech_prob": 0.74, "compression_ratio": 1.3, "words": [{"word": "Thank", "start": 3.0, "end": 3.5, "probability": 0.28}]},
        {"segment_index": 3, "start_sec": 5.0, "end_sec": 8.0, "text": "Garbled phantom line.", "avg_logprob": -1.45, "no_speech_prob": 0.50, "compression_ratio": 1.5, "words": [{"word": "Garbled", "start": 5.0, "end": 6.0, "probability": 0.19}]},
        {"segment_index": 4, "start_sec": 8.0, "end_sec": 10.0, "text": "Weak murmur", "avg_logprob": -1.08, "no_speech_prob": 0.62, "compression_ratio": 1.2, "words": [{"word": "Weak", "start": 8.0, "end": 9.0, "probability": 0.35}, {"word": "murmur", "start": 9.0, "end": 10.0, "probability": 0.31}]},
    ]
    kept, dropped = filter_hallucinated_segments(raw_segs)
    assert dropped == 4
    assert len(kept) == 1
    rel = assess_transcript_reliability(
        kept,
        detected_language="en",
        explicit_hint="auto",
        container_language="eng",
        language_probe={"reliable": False, "reason": "unstable_language_detection"},
        filtered_count=dropped,
        duration_sec=10.0,
    )
    assert rel["status"] == "unreliable"
    assert rel["generated_copy_allowed"] is False

    # End-to-end guard: Autopilot must block automatic hooks/titles/captions when transcript is unreliable
    video = tmp_path / "noisy_cinema.mp4"
    _mux_tagged_mp4(video, audio_lang_tag="eng")
    src = container.ingestion.ingest_local_file(video, title="Cinema Score Clip", permission_verified=True)["source"]

    monkeypatch.setattr(
        container.transcription,
        "_transcribe_wav",
        lambda *a, **kw: {"language": "en", "segments": raw_segs},
    )
    t_res = container.transcription.transcribe_source(src["id"])
    assert t_res["transcription_reliability"] == "unreliable"

    with pytest.raises(ValueError, match="Transcript is unreliable"):
        container.autopilot.run_production_pipeline(source_id=src["id"], use_gemini=False)

    # Manual clip creation from moment must withhold unreliable suggested title/hook and auto-captions
    with container.db.session() as session:
        m = MomentCandidate(
            source_id=src["id"],
            start_sec=0.1,
            end_sec=2.3,
            duration_sec=2.2,
            category="hook",
            hook_line="Sup rescue streamers hallucinated hook",
            suggested_title="Hallucinated Title",
            suggested_description="Hallucinated Desc",
            verbatim_transcript="Weak murmur",
        )
        session.add(m)
        session.flush()
        moment_id = m.id

    clip = container.editor.create_clip_from_moment(source_id=src["id"], moment_id=moment_id)
    assert clip["title"] == "Clip from Cinema Score Clip"
    assert clip["hook_text"] is None
    assert clip["hook_style"] == "none"

    tl = container.editor.graphics_timeline(clip["id"])
    assert tl.captions_override == []


def test_hinglish_mixed_script_and_probe_routing(container, tmp_path: Path):
    prof = detect_script_profile("यह podcast बहुत crazy growth दे रहा है")
    assert prof["mixed_hindi_english_script"] is True
    assert prof["devanagari_chars"] >= 4
    assert prof["latin_chars"] >= 4

    # Verify Hinglish selection uses multilingual model + prompt without locking .en
    from clipflow.services.transcription import select_whisper_model
    model, lang, prompt = select_whisper_model(container.settings, "mlx_whisper", "hinglish")
    assert ".en" not in model
    assert lang is None
    assert prompt == HINGLISH_PROMPT


def test_browser_graphics_diagnostics_and_no_silent_degradation(client, tmp_path: Path, monkeypatch):
    env_diag = inspect_graphics_environment()
    assert env_diag["playwright_core_available"] is True
    assert env_diag["three_available"] is True
    assert env_diag["ready_browser_captions"] is True
    assert env_diag["ready_3d_depth"] is True
    assert env_diag["missing"] == []

    sys_status = client.get("/api/system/status")
    assert sys_status.status_code == 200
    assert sys_status.json()["graphics"]["ready_3d_depth"] is True

    video = tmp_path / "gfx_diag.mp4"
    _mux_tagged_mp4(video, audio_lang_tag="en")
    src = client.post(
        "/api/sources/ingest-local",
        json={"file_path": str(video), "permission_verified": True},
    ).json()["source"]

    with client.app.state.ctx.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=src["id"],
                segment_index=0,
                start_sec=0.1,
                end_sec=2.0,
                text="Graphics check.",
                words_json=json.dumps([
                    {"word": "Graphics", "start": 0.1, "end": 0.9},
                    {"word": "check.", "start": 0.9, "end": 1.8},
                ]),
            )
        )

    clip_non_strict = client.post(
        "/api/clips",
        json={
            "source_id": src["id"],
            "title": "Fallback Diagnostic Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 2.2,
            "hook_text": "GRAPHICS",
            "hook_style": "title_card",
            "auto_render": False,
            "style_overrides": {"graphics_renderer": "browser", "subtitle_style": "luxury_editorial"},
        },
    ).json()

    # Simulate missing graphics dependencies -> legitimate fallback must report editorial + warning
    import clipflow.core.browser_graphics as bg
    monkeypatch.setattr(bg, "resolve_graphics_node_modules", lambda: None)

    prev = client.post(f"/api/clips/{clip_non_strict['id']}/preview-frame", json={"time_sec": 0.5})
    assert prev.status_code == 200
    assert prev.headers["X-ClipFlow-Graphics-Renderer"] == "editorial"
    assert "playwright-core" in prev.headers.get("X-ClipFlow-Graphics-Warning", "")

    rend = client.post(f"/api/clips/{clip_non_strict['id']}/render?async_job=false&quality=draft")
    assert rend.status_code == 200
    assert rend.json()["graphics_renderer"] == "editorial"
    assert "Browser graphics unavailable" in (rend.json()["graphics_warning"] or "")

    # Strict mode must fail loudly rather than degrading silently
    clip_strict = client.post(
        "/api/clips",
        json={
            "source_id": src["id"],
            "title": "Strict Browser Clip",
            "trim_start_sec": 0.0,
            "trim_end_sec": 2.2,
            "hook_text": "STRICT",
            "hook_style": "title_card",
            "auto_render": False,
            "style_overrides": {
                "graphics_renderer": "browser",
                "strict_graphics_renderer": True,
                "subtitle_style": "luxury_editorial",
            },
        },
    ).json()

    prev_strict = client.post(f"/api/clips/{clip_strict['id']}/preview-frame", json={"time_sec": 0.5})
    assert prev_strict.status_code == 422
    rend_strict = client.post(f"/api/clips/{clip_strict['id']}/render?async_job=false&quality=draft")
    assert rend_strict.status_code == 422
