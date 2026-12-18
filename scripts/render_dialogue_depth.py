"""Render the validated dialogue plan with a local, sandboxed 3D stage."""

import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from clipflow.core.browser_graphics import render_environment
from clipflow.core.dialogue_direction import direct_dialogue
from clipflow.core.graphics_timeline import GraphicsTimeline

ROOT = Path(__file__).resolve().parents[1]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dialogue",type=Path)
    cli.add_argument("timeline",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--sample", type=float, nargs="+")
    cli.add_argument("--attribution", default="INTERVIEW EXCERPT")
    args=cli.parse_args()
    raw=json.loads(args.timeline.read_text())
    spec=direct_dialogue(GraphicsTimeline.model_validate(raw.get("editorial_plan") or raw))
    fps=30
    length=spec["duration"]+.68
    job=spec | dict(width=648,height=1152,attribution=args.attribution[:64],
                    frames=args.sample or [(i+.5)/fps for i in range(math.ceil(length*fps))])
    node,ffmpeg=(shutil.which(name) for name in ("node","ffmpeg"))
    if not node or not ffmpeg:
        cli.error("Node and FFmpeg are required.")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as scratch:
        env=render_environment(scratch)
        if args.sample:
            with args.output.open("wb") as sink:
                subprocess.run([node,str(ROOT/"graphics/dialogue-depth.cjs")],
                               input=json.dumps(job).encode(),stdout=sink,env=env,check=True,timeout=600)
            return
        dest=Path(scratch)/"render.mp4"
        cmd=[ffmpeg,"-v","error","-y","-f","image2pipe","-framerate",str(fps),"-c:v","mjpeg",
             "-i","pipe:0","-i",str(args.dialogue),"-map","0:v:0","-map","1:a:0",
             "-vf","scale=1080:1920:flags=lanczos,format=yuv420p","-c:v","h264_videotoolbox",
             "-b:v","9M","-af","apad","-t",str(length),"-c:a","aac",
             "-b:a","192k","-movflags","+faststart",str(dest)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, env=env) as encoder:
            try:
                subprocess.run([node,str(ROOT/"graphics/dialogue-depth.cjs")],
                               input=json.dumps(job).encode(),stdout=encoder.stdin,env=env,check=True,timeout=600)
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("VideoToolbox could not encode the depth render.")
        dest.replace(args.output)


if __name__=="__main__":
    main()
