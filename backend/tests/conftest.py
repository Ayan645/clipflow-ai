from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import pytest
from fastapi.testclient import TestClient

from clipflow.config import Settings
from clipflow.container import AppContainer
from clipflow.core.secrets import SUPPORTED_SECRET_KEYS


@pytest.fixture(autouse=True)
def isolated_credentials(monkeypatch):
    for key in SUPPORTED_SECRET_KEYS:
        monkeypatch.delenv(key.upper(), raising=False)
        monkeypatch.delenv("CLIPFLOW_SECRET_" + key.upper(), raising=False)


@pytest.fixture()
def tmp_settings(tmp_path: Path) -> Settings:
    s = Settings(
        base_dir=Path(__file__).resolve().parents[2],
        data_dir=tmp_path / "clipflow_data",
        hardware_profile="auto",
        user_country="US",
    )
    s.ensure_directories()
    return s


@pytest.fixture()
def container(tmp_settings: Settings):
    ctx = AppContainer(settings=tmp_settings, use_keyring=False)
    yield ctx
    ctx.db.dispose()


@pytest.fixture()
def client(tmp_settings: Settings, monkeypatch):
    monkeypatch.setenv("CLIPFLOW_DATA_DIR", str(tmp_settings.resolved_data_dir()))
    from clipflow.main import create_app

    app = create_app(settings=tmp_settings, start_worker=False, use_keyring=False)
    with TestClient(app, base_url="http://127.0.0.1") as tc:
        yield tc


@pytest.fixture(scope="session")
def sample_video_path(tmp_path_factory) -> Path:
    """Create a real 7-second 1280x720 H.264 MP4 with a scene cut and speech-like/silent audio segments."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed on host")

    out_dir = tmp_path_factory.mktemp("media")
    out_mp4 = out_dir / "sample_podcast.mp4"

    # Segment 1 (0..3.5s): dark slate blue with 440Hz tone (0..1.6s) + silence (1.6..3.2s) + tone (3.2..3.5s)
    # Segment 2 (3.5..7.0s): warm slate red scene cut with 554Hz tone
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi", "-i", "color=c=#1e3a5f:s=1280x720:d=3.5:r=30",
        "-f", "lavfi", "-i", "color=c=#7f1d1d:s=1280x720:d=3.5:r=30",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1.6:sample_rate=48000",
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:d=1.6",
        "-f", "lavfi", "-i", "sine=frequency=554:duration=3.8:sample_rate=48000",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a][4:a]concat=n=3:v=0:a=1[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return out_mp4
