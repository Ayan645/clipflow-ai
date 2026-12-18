"""Local PNG stream from a fixed browser composition. No source media enters Chrome."""
from pathlib import Path
import json
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
GRAPHICS_DIR = REPO_ROOT / "graphics"
WORKER = GRAPHICS_DIR / "frames.cjs"


def _common_checkout_root() -> Path | None:
    """Resolve the shared git checkout root cleanly when running inside a secondary worktree."""
    git_entry = REPO_ROOT / ".git"
    if not git_entry.is_file():
        return None
    try:
        content = git_entry.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not content.startswith("gitdir:"):
        return None
    gitdir = Path(content.split(":", 1)[1].strip())
    if not gitdir.is_absolute():
        gitdir = (REPO_ROOT / gitdir).resolve()
    commondir_file = gitdir / "commondir"
    if commondir_file.is_file():
        rel = commondir_file.read_text(encoding="utf-8").strip()
        common_git = (gitdir / rel).resolve()
        return common_git.parent
    return None


def resolve_graphics_node_modules() -> Path | None:
    """Find checkout graphics/node_modules containing pinned runtime packages."""
    candidates = [GRAPHICS_DIR / "node_modules"]
    common_root = _common_checkout_root()
    if common_root is not None:
        candidates.append(common_root / "graphics" / "node_modules")

    # Prefer a complete installation containing both playwright-core and three.
    for cand in candidates:
        if (cand / "playwright-core").is_dir() and (cand / "three").is_dir():
            return cand
    for cand in candidates:
        if (cand / "playwright-core").is_dir():
            return cand
    return None


def inspect_graphics_environment() -> dict[str, Any]:
    """Check Node, graphics packages, worker files, and browser availability without side effects."""
    node_bin = shutil.which("node")
    node_modules = resolve_graphics_node_modules()
    has_playwright = bool(node_modules and (node_modules / "playwright-core").is_dir())
    has_three = bool(node_modules and (node_modules / "three").is_dir())
    chrome_candidates = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    has_chrome = any(p.exists() for p in chrome_candidates) or bool(shutil.which("google-chrome") or shutil.which("chromium"))

    missing: list[str] = []
    if not node_bin:
        missing.append("node")
    if not WORKER.exists():
        missing.append("graphics/frames.cjs")
    if not has_playwright:
        missing.append("playwright-core")
    if not has_three:
        missing.append("three")
    if not has_chrome:
        missing.append("chrome_channel")

    return {
        "worker_exists": WORKER.exists(),
        "node_available": bool(node_bin),
        "node_modules_path": str(node_modules) if node_modules else None,
        "playwright_core_available": has_playwright,
        "three_available": has_three,
        "chrome_available": has_chrome,
        "ready_browser_captions": bool(node_bin and WORKER.exists() and has_playwright and has_chrome),
        "ready_3d_depth": bool(node_bin and has_playwright and has_three and has_chrome),
        "missing": missing,
        "install_command": "npm ci --prefix graphics",
    }


def render_environment(scratch=None):
    env = {"PATH": os.defpath, "LANG": "en_US.UTF-8"}
    node_modules = resolve_graphics_node_modules()
    if node_modules is not None:
        env["NODE_PATH"] = str(node_modules)
    if scratch is not None:
        env.update(HOME=str(scratch), TMPDIR=str(scratch))
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def browser_frames(spec, sink, scratch):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Install Node and run `npm ci --prefix graphics` to enable browser captions.")
    node_modules = resolve_graphics_node_modules()
    if not node_modules or not (node_modules / "playwright-core").is_dir():
        raise RuntimeError(
            "Missing local graphics dependency 'playwright-core'. Run `npm ci --prefix graphics` in the repository root."
        )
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
