"""Reproduce the local review edits with an existing authorized lab database."""

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import time

from clipflow.config import Settings
from clipflow.container import AppContainer
from clipflow.db.models import Clip


PASSAGES = {
    "motivation": (2238.900, 2260.430, "Beyond the game", 18),
    "emotional": (1312.320, 1354.730, "", 4),
    "editorial": (4363.650, 4395.470, "", 20),
    "reference-offer": (4363.650, 4379.266, "", 20),
    "person-led-offer": (4363.650, 4379.266, "", 20),
    "holdout": (4159.150, 4192.480, "", 25),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path, help="Existing data/ronaldo-lab directory")
    parser.add_argument("output", type=Path, help="Separate local review directory")
    parser.add_argument("passage", choices=PASSAGES)
    parser.add_argument("--quality", choices=("draft", "final"), default="draft")
    parser.add_argument("--baseline", action="store_true", help="Reuse the original clip style")
    args = parser.parse_args()
    lab, output = args.lab.resolve(), args.output.resolve()
    db = output / "clipflow.db"
    if lab == output or lab in output.parents or not (lab / db.name).is_file():
        parser.error("Use the existing lab and a separate output directory.")
    output.mkdir(parents=True, exist_ok=True)
    if not db.exists():
        with sqlite3.connect((lab / db.name).as_uri() + "?mode=ro", uri=True) as source:
            with sqlite3.connect(db) as target:
                source.backup(target)
        for group in ("models", "scenes"):
            shutil.copytree(lab / "cache" / group, output / "cache" / group, dirs_exist_ok=True)

    ctx = AppContainer(Settings(data_dir=output), use_keyring=False)
    start, end, title, old_id = PASSAGES[args.passage]
    if args.baseline:
        with ctx.db.session() as session:
            clip = session.get(Clip, old_id)
            clip.trim_start_sec, clip.trim_end_sec, clip.remove_silence = start, end, False
        clip_id = old_id
    else:
        template = next(t for t in ctx.editor.list_templates() if t["name"] == "Studio Podcast")
        overrides = {
            "caption_mode": "single_word",
            "graphics_renderer": "editorial",
            "vox_callouts_enabled": args.passage in {"editorial", "reference-offer", "person-led-offer"},
            "effects": {"color_grade_preset": "none"},
            "sound_design": {"sound_design_enabled": False},
        }
        if args.passage == "emotional":
            overrides["subtitle_font_size"] = 90
        if args.passage in {"motivation", "editorial", "reference-offer", "person-led-offer"}:
            overrides["subtitle_position_y_pct"] = .64
        if args.passage == "person-led-offer":
            overrides["wide_portrait"] = dict(start=4367.2, end=4371.24, upper_center=.735, lower_center=.268)
        clip = ctx.editor.create_clip_from_moment(
            source_id=1, template_id=template["id"], trim_start_sec=start, trim_end_sec=end,
            style_overrides=overrides, hook_text=title or None,
            hook_style="animated_headline" if title else "none", hook_duration_sec=2.6,
        )
        clip_id = clip["id"]
        ctx.review.update_clip(clip_id, {"crop_mode": "auto_podcast_director", "remove_silence": False})

    started = time.monotonic()
    result = ctx.editor.render_clip(clip_id, quality=args.quality)
    result["elapsed"] = round(time.monotonic() - started, 2)
    variant = "old" if args.baseline else args.quality
    target = output / f"{args.passage}-{variant}"
    shutil.copyfile(result["output_video_path"], target.with_suffix(".mp4"))
    target.with_suffix(".json").write_text(json.dumps(result, indent=2))
    print(f"{result['frames_rendered']} frames in {result['elapsed']} seconds")


if __name__ == "__main__":
    main()
