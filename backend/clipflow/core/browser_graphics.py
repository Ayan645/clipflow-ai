"""Local PNG stream from a fixed browser composition. No source media enters Chrome."""
from pathlib import Path
import json
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory

WORKER = Path(__file__).resolve().parents[3] / "graphics/frames.cjs"


def render_environment(scratch=None):
    env = {"PATH": os.defpath, "LANG": "en_US.UTF-8"}
    if scratch is not None:
        env.update(HOME=str(scratch), TMPDIR=str(scratch))
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def browser_frames(spec, sink, scratch):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Install Node and run npm ci --prefix graphics to enable browser captions.")
    try:
        subprocess.run([node, str(WORKER)], input=json.dumps(spec).encode(), stdout=sink,
                       cwd=scratch, env=render_environment(scratch), stderr=subprocess.PIPE, check=True,
                       timeout=max(60, len(spec["frames"])*3))
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode(errors="replace").strip()[-1200:]
        raise RuntimeError(f"Browser graphics failed: {detail}") from exc


def alpha_movie(path, ffmpeg, timeline, groups, width, height, fps, count):
    if count > fps*180 or width*height > 1920*1080:
        raise ValueError("Browser graphics support clips up to three minutes and 1080p.")
    spec = dict(timeline.model_dump(exclude={"captions_override"}), groups=groups,
                width=width, height=height, fps=fps, frames=list(range(count)))
    with TemporaryDirectory(prefix="clipflow-layer-") as scratch:
        cmd = [ffmpeg, "-y", "-v", "error", "-f", "image2pipe", "-framerate", f"{fps:.3f}",
               "-c:v", "png", "-i", "pipe:0", "-c:v", "qtrle", "-pix_fmt", "argb", str(path)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, env=render_environment(scratch)) as encoder:
            try:
                browser_frames(spec, encoder.stdin, scratch)
            finally:
                encoder.stdin.close()
            if encoder.wait(timeout=120):
                raise RuntimeError("FFmpeg could not encode the transparent graphics layer.")
