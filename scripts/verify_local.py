"""Exercise ClipFlow on an isolated macOS workstation using local MLX weights and synthetic speech."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import zipfile

import httpx
import uvicorn


def generate_fixtures(directory: Path) -> None:
    face = Path(__file__).resolve().parents[1] / "backend/tests/fixtures/astronaut.jpg"
    def ffmpeg(*args):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str, args)], cwd=directory, check=True)

    for name, voice, sentence, x in [
        ("single", "Samantha", "Here is the biggest mistake people make when recording a podcast. They forget to check the microphone before the first question.", 24),
        ("second", "Daniel", "I disagree. The secret is to tell a story that the audience will remember. Start with one clear question.", 376),
    ]:
        subprocess.run(["say", "-v", voice, "-r", "150", "-o", f"{name}.aiff", sentence], cwd=directory, check=True)
        ffmpeg("-loop", "1", "-i", face, "-i", f"{name}.aiff", "-vf",
               f"pad=640:360:{x}:60:{'navy' if x > 300 else 'black'},fps=24",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-ar", "44100", "-shortest", f"{name}.mp4")
    (directory / "concat.txt").write_text("file 'single.mp4'\nfile 'second.mp4'\n")
    ffmpeg("-f", "concat", "-safe", "0", "-i", "concat.txt", "-c", "copy", "multi.mp4")
    ffmpeg("-i", "single.mp4", "-vf", "scale=160:90", "-c:v", "libx264", "-c:a", "copy", "low.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:d=6:r=24", "-f", "lavfi",
           "-i", "anullsrc=r=16000:cl=mono:d=6", "-c:v", "libx264", "-c:a", "aac", "silent.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=gray:s=160x90:d=1800:r=1", "-c:v", "libx264", "long.mp4")


@contextmanager
def local_api():
    from clipflow.main import create_app

    app = create_app(use_keyring=False)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            deadline = time.monotonic() + 60
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("The isolated local server did not start.")
                time.sleep(.05)
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}/api/",
                              timeout=300, trust_env=False) as client:
                yield client
        finally:
            server.should_exit = True
            thread.join()


def workflow(client: httpx.Client, directory: Path, campaign_id: int, name: str) -> dict:
    def post(path, body=None):
        response = client.post(path, json=body)
        response.raise_for_status()
        return response.json()

    def completed(job_id):
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            response = client.get(f"jobs/{job_id}")
            response.raise_for_status()
            job = response.json()
            if job["status"] == "completed":
                return job["result"]
            if job["status"] in {"dead_letter", "cancelled"}:
                raise RuntimeError(job["error_message"])
            time.sleep(.1)
        raise TimeoutError(f"Job {job_id} exceeded five minutes.")

    started = time.monotonic()
    data = {"file_path": str(directory / f"{name}.mp4"), "auto_transcribe": False, "permission_verified": True}
    src = post("sources/ingest-local", data)["source"]
    assert post("sources/ingest-local", data)["deduplicated"]
    sid = src["id"]
    transcript = completed(post(f"sources/{sid}/transcribe", {})["job_id"])
    words = [w for seg in client.get(f"sources/{sid}/transcript").json()["segments"] for w in seg["words"]]
    spoken = name in {"single", "multi", "low"}
    assert bool(words) == spoken
    if spoken:
        assert "microphone" in " ".join(w["word"].lower() for w in words)
        assert post(f"sources/{sid}/transcribe", {"async_job": False})["cached"]
    selected = completed(post(f"sources/{sid}/detect-moments", {
        "use_gemini": False, "campaign_id": campaign_id, "min_duration_sec": 5, "max_duration_sec": 30,
    })["job_id"])
    mids = selected["created_moment_ids"]
    assert bool(mids) == spoken
    clip_args = {"source_id": sid, "campaign_id": campaign_id, "moment_id": mids[0] if mids else None}
    if name == "long":
        clip_args.update(trim_start_sec=1794, trim_end_sec=1799)
    clip = post("clips", clip_args)
    cid = clip["id"]
    rendered = completed(clip["render_job_id"])
    preview = client.get(f"clips/{cid}/video")
    preview.raise_for_status()
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,start_time,duration",
        "-of", "json", rendered["output_video_path"],
    ]))["streams"]
    assert (streams[0]["codec_name"], streams[0]["width"], streams[0]["height"]) == ("h264", 1080, 1920)
    if src["has_audio"]:
        assert streams[1]["codec_name"] == "aac"
        assert abs(float(streams[0]["duration"]) - float(streams[1]["duration"])) < .09
    assert post(f"clips/{cid}/approve", {"approved_by": "Fixture QA"})["review_status"] == "approved"
    job = post("distribution/jobs", {"clip_id": cid, "platform": "manual_export", "mode": "manual_export"})
    assert job["status"] == "export_ready"
    bundle = client.get(f"clips/{cid}/export/clip_{cid}_bundle.zip")
    bundle.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert archive.testzip() is None and archive.read(f"clip_{cid}.mp4") == preview.content
        assert bool(archive.read(f"clip_{cid}.srt")) == spoken
    metric = post("analytics/performance", {
        "clip_id": cid, "platform": "manual", "raw_views": 2500, "eligible_views": 2000,
    })
    assert metric["earnings"]["net_estimated_usd"] == 3.6
    return {"fixture": name, "source_seconds": src["duration_sec"], "words": len(words),
            "transcript_segments": transcript["segments"], "highlight_method": selected["analysis_method"],
            "candidates": len(mids), "frames": rendered["frames_rendered"], "encoder": rendered["encoder_used"],
            "streams": streams, "preview_sha256": hashlib.sha256(preview.content).hexdigest(),
            "bundle_bytes": len(bundle.content), "elapsed_s": round(time.monotonic() - started, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Directory containing MLX English Whisper weights")
    parser.add_argument("--output", type=Path, required=True, help="New directory for fixtures, database and evidence")
    parser.add_argument("--face-model", type=Path, help="Optional cached MediaPipe face_landmarker.task")
    args = parser.parse_args()
    model = args.model.resolve()
    if not (model / "config.json").is_file():
        parser.error("Provide a downloaded MLX Whisper model directory.")
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    data = directory / "data"
    os.environ.update(CLIPFLOW_DATA_DIR=str(data), CLIPFLOW_WHISPER_MODEL=str(model),
                      HF_HUB_OFFLINE="1", CLIPFLOW_HARDWARE_PROFILE="apple_silicon",
                      CLIPFLOW_USER_COUNTRY="US", CLIPFLOW_MAX_CONCURRENT_JOBS="1")
    if args.face_model:
        cache = data / "cache/models"
        cache.mkdir(parents=True)
        shutil.copyfile(args.face_model, cache / "face_landmarker.task")
    generate_fixtures(directory)
    with local_api() as client:
        campaign = client.post("campaigns", json={
            "title": "Generated audit fixture", "cpm_usd": 2, "total_budget_usd": 100,
            "platform_fee_pct": 10, "min_clip_duration_sec": 3, "max_clip_duration_sec": 60,
        })
        campaign.raise_for_status()
        cases = [workflow(client, directory, campaign.json()["id"], name)
                 for name in ("single", "multi", "low", "silent", "long")]
    with sqlite3.connect(data / "clipflow.db") as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("pragma foreign_key_check").fetchall() == []
        assert db.execute("select count(*) from clips where review_status='approved'").fetchone() == (5,)
        assert db.execute("select sum(paid_usd), sum(net_estimated_usd) from earnings_entries").fetchone() == (0, 18)
    (directory / "results.json").write_text(json.dumps(cases, indent=2) + "\n")
    print(f"Verified five fixture exports and reopened SQLite. Evidence in {directory}")


if __name__ == "__main__":
    main()
