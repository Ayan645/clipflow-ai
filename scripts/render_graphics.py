"""Render a graphics timeline against an already cut CFR plate, or preview a transparent frame."""
from __future__ import annotations

import argparse
import contextlib
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from PIL import Image

from clipflow.core.graphics_qc import caption_position, sample_faces
from clipflow.core.browser_graphics import browser_frames, render_environment
from edit_timeline import load_revision
from clipflow.core.typography import group_semantic_phrases, render_editorial_subtitle_strip, render_hook_overlay


def editorial(spec, sink):
    w, h = spec["width"], spec["height"]
    groups = iter(spec["groups"])
    group = next(groups, None)
    for frame in spec["frames"]:
        t = frame / spec["fps"]
        layer = Image.new("RGBA", (w, h))
        if spec["hook_text"] and t < spec["hook_duration_sec"]:
            hook = render_hook_overlay(w, h, spec["hook_text"], "cinematic_editorial",
                                       t_out=t, hook_duration_sec=spec["hook_duration_sec"],
                                       safe_left=w//12, safe_right=w-w//12, safe_top=h//10,
                                       scale_factor=w/1080, font_family=spec["font_family"],
                                       secondary_font_family=spec["secondary_font_family"])
            if hook is not None:
                layer.alpha_composite(hook)
        while group and t >= group["end"]:
            group = next(groups, None)
        if group and t >= group["start"]:
            words = group["words"]
            idx = max((i for i, word in enumerate(words) if word["start"] <= t), default=0)
            strip_h = round(h / 5)
            strip, dy = render_editorial_subtitle_strip(
                w, strip_h, words, idx, "modern_podcast", spec["subtitle_font_size"],
                spec["subtitle_primary_color"], spec["subtitle_highlight_color"],
                font_family=spec["font_family"], secondary_font_family=spec["secondary_font_family"],
                font_weight=spec["font_weight"],
                safe_left=w//12, safe_right=w-w//12, scale_factor=w/1080,
                anim_progress=min(1., round((t-group["start"])/.2*5)/5))
            layer.alpha_composite(strip, (0, round(h*spec["subtitle_position_y_pct"]-strip_h/2)+dy))
        layer.save(sink, "PNG", compress_level=1)


def render(plate, timeline, output, engine, frame=None, avoid_faces=False):
    plate = plate.resolve(strict=True)
    if plate.suffix.lower() not in {".mp4", ".mov"}:
        raise ValueError("Supply a local constant-frame-rate MP4 or MOV clean plate.")
    if output.resolve() == plate:
        raise ValueError("Choose a separate output for the composite.")
    if output.suffix.lower() != (".mp4" if frame is None else ".png"):
        raise ValueError("Use .mp4 for composites and .png for preview frames.")
    probe = shutil.which("ffprobe")
    encoder = shutil.which("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="clipflow-graphics-") as scratch:
        env = render_environment(scratch)
        stream = json.loads(subprocess.check_output([
            probe, "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
            "-show_streams", "-of", "json", str(plate)], env=env))["streams"][0]
        w, h = stream["width"], stream["height"]
        rate = Fraction(stream["avg_frame_rate"])
        count = int(stream["nb_frames"])
        if (w*h > 1920*1080 or min(w,h) < 96 or not 0 < rate <= 60
                or not 0 < count <= rate*180 or rate != Fraction(stream["r_frame_rate"])):
            raise ValueError("Supply a CFR clean plate up to 1080p, 60 fps and 180 seconds.")
        first = round(timeline.plate_offset_sec * rate)
        if timeline.plate_duration_sec is not None:
            requested = round(timeline.plate_duration_sec * rate)
            if requested < 1 or first+requested > count+1:
                raise ValueError("Timeline range extends outside the plate.")
            count = min(requested, count-first)
        elif first:
            raise ValueError("An offset requires an explicit duration.")
        if frame is not None and not 0 <= frame < count:
            raise ValueError("Preview frame is outside the plate.")
        data = timeline.model_dump()
        words = data.pop("captions_override")
        if any(word["end"] > (count+1)/rate for word in words):
            raise ValueError("Caption timestamps extend beyond the clean plate.")
        spec = dict(data, width=w, height=h, fps=float(rate), frames=list(range(count)) if frame is None else [frame],
                    groups=group_semantic_phrases(words))
        if avoid_faces and spec["groups"]:
            times = [first/float(rate)+(g["start"]+g["end"])/2 for g in spec["groups"]]
            stride = max(1, (len(times)+119)//120)
            faces = list(sample_faces(plate, times[::stride]))
            spec["subtitle_position_y_pct"] = caption_position(spec["subtitle_position_y_pct"], faces)
        with tempfile.TemporaryDirectory(dir=output.parent) as stage_dir:
            stage = Path(stage_dir) / output.name
            with contextlib.ExitStack() as stack:
                if frame is None:
                    ff = stack.enter_context(subprocess.Popen([
                        encoder, "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file", "-ss", str(first/float(rate)),
                        "-t", str(count/float(rate)), "-i", str(plate),
                        "-f", "image2pipe", "-framerate", str(rate), "-vcodec", "png", "-i", "pipe:0",
                        "-filter_complex", "[0:v][1:v]overlay=eof_action=pass[v]", "-map", "[v]", "-map", "0:a?",
                        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac" if first or timeline.plate_duration_sec is not None else "copy",
                        "-movflags", "+faststart", str(stage)], stdin=subprocess.PIPE, env=env))
                    sink = ff.stdin
                    stack.callback(sink.close)
                else:
                    sink = stack.enter_context(stage.open("wb"))
                if engine == "browser":
                    browser_frames(spec, sink, scratch)
                else:
                    editorial(spec, sink)
                sink.close()
                if frame is None and ff.wait(timeout=120):
                    raise RuntimeError("FFmpeg failed to composite the graphics.")
            stage.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path)
    parser.add_argument("timeline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--engine", choices=["browser", "editorial"], default="editorial")
    parser.add_argument("--frame", type=int)
    parser.add_argument("--avoid-faces", action="store_true")
    args = parser.parse_args()
    render(args.plate, load_revision(args.timeline).current,
           args.output, args.engine, args.frame, args.avoid_faces)


if __name__ == "__main__":
    main()
