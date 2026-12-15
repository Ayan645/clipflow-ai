"""Source-native creative planning and local montage export."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from clipflow.config import Settings
from clipflow.core.browser_graphics import render_environment
from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline
from clipflow.core.hardware import build_ffmpeg_encoder_args, detect_hardware
from clipflow.db.models import SourceMedia
from clipflow.services.ingestion import probe_media, staged_file, verify_source_file

Category = Literal["film", "podcast", "gaming", "documentary", "promo", "unknown"]

# These are proposed treatments. Each render path declares the operations it supports.
TREATMENTS = {
    "film": "Preserve the source composition. Sequence shots around visual continuity and dramatic progression.",
    "podcast": "Frame verified speakers around complete thoughts. Use single-word dialogue captions.",
    "gaming": "Preserve gameplay and HUD visibility. Reframe only with verified facecam and event timing.",
    "documentary": "Retain explanatory context. Add visuals only when they clarify a grounded fact.",
    "promo": "Preserve product visibility, brand elements and authored transitions.",
    "unknown": "Preserve the source composition and sound. Request editorial context before applying effects.",
}
CATEGORY_MARKERS = {
    "film": r"\b(?:scenepack|feature film|film montage)\b",
    "podcast": r"\b(?:podcast|interview|roundtable)\b",
    "gaming": r"\b(?:gameplay|esports|gaming|twitch vod)\b",
    "documentary": r"\b(?:documentary|video essay|explainer)\b",
    "promo": r"\b(?:product demo|product launch|promo|commercial spot)\b",
}
_MEDIA_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska,webm,avi"]
_RENDER_SLOT = threading.Lock()


class ShotWindow(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)
    reason: str = Field(min_length=1, max_length=300)
    keep_entire_window: bool = False


class CreativePlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    category: Category | None = None
    concept: str = Field(default="", max_length=300)
    shots: list[ShotWindow] = Field(min_length=1, max_length=12)


class CreativeRenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    timeline: GraphicsTimeline
    quality: Literal["draft", "final"] = "draft"
    audio: Literal["shot_audio", "silence", "continuous_source"] = "shot_audio"
    audio_start_sec: float | None = Field(default=None, ge=0)


def permitted_source(source: SourceMedia) -> Path:
    if (
        source.source_type != "local_file"
        or not source.permission_verified
        or source.ownership_type not in {"owned_creator", "licensed_partner", "creative_commons", "licensed_asset"}
        or json.loads(source.allowed_campaign_ids_json or "[]")
    ):
        raise PermissionError("Creative export requires a verified local source with unrestricted editing rights.")
    return verify_source_file(source)


def classify_source(title: str, explicit: Category | None) -> tuple[str, str]:
    if explicit is not None:
        return explicit, "editor selection"
    matches = [category for category, pattern in CATEGORY_MARKERS.items() if re.search(pattern, title, re.I)]
    if len(matches) == 1:
        return matches[0], "source title"
    return "unknown", "insufficient category evidence"


def _ffmpeg(settings: Settings):
    caps = detect_hardware(settings.hardware_profile)
    if not caps.ffmpeg_path:
        raise RuntimeError("Install FFmpeg before building a creative edit.")
    return caps


def _run(ffmpeg: str, args: list[str], scratch: Path) -> str:
    try:
        result = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", *args],
            env=render_environment(scratch), capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("This edit exceeded the processing limit. Try shorter source windows.") from exc
    if result.returncode:
        raise RuntimeError(f"FFmpeg could not process this edit. {result.stderr[-500:].strip()}")
    return result.stderr


def observe_cuts(settings: Settings, path: Path, digest: str, start: float, end: float) -> list[float]:
    version = f"{digest}:scene-v1:{start:.6f}:{end:.6f}"
    cache = settings.scene_cache_dir / (hashlib.sha256(version.encode()).hexdigest() + ".json")
    if cache.is_file():
        try:
            cached = json.loads(cache.read_text())
            if isinstance(cached, list) and all(isinstance(t, (int, float)) and start < t < end for t in cached):
                return cached
        except (ValueError, OSError):
            pass

    caps = _ffmpeg(settings)
    decoder = ["-hwaccel", "videotoolbox"] if caps.video_encoder == "h264_videotoolbox" else []
    args = [
        "-loglevel", "info", "-threads", "2", "-filter_threads", "1",
        "-ss", f"{start:.6f}", "-t", f"{end-start:.6f}", *_MEDIA_INPUT, "-i", str(path),
        "-map", "0:v:0", "-an",
        "-vf", r"scale=256:-2,select=gt(scene\,0.30),showinfo",
        "-f", "null", "-",
    ]
    with tempfile.TemporaryDirectory() as scratch_dir:
        scratch = Path(scratch_dir)
        try:
            log = _run(caps.ffmpeg_path, [*decoder, *args], scratch)
        except RuntimeError:
            if not decoder:
                raise
            log = _run(caps.ffmpeg_path, args, scratch)

    times = sorted({round(start + float(t), 6) for t in re.findall(r"pts_time:([0-9.]+)", log)})
    times = [t for t in times if start < t < end]
    cache.parent.mkdir(parents=True, exist_ok=True)
    with staged_file(cache.parent, ".json") as stage:
        stage.write_text(json.dumps(times))
        stage.replace(cache)
    return times


def build_creative_plan(settings: Settings, source: SourceMedia, request: CreativePlanRequest) -> dict:
    path = permitted_source(source)
    category, category_evidence = classify_source(source.title, request.category)
    previous_end = 0.0
    for shot in request.shots:
        if not previous_end <= shot.start_sec < shot.end_sec <= source.duration_sec:
            raise ValueError("Shot windows must be in source order, disjoint, and inside the video.")
        if not 0.5 <= shot.end_sec - shot.start_sec <= 45:
            raise ValueError("Each shot window must span 0.5 to 45 seconds.")
        previous_end = shot.end_sec
    if sum(shot.end_sec - shot.start_sec for shot in request.shots) > 120:
        raise ValueError("Analyze at most 120 seconds of selected source windows per request.")

    cursor = 0.0
    ranges = []
    events = []
    observations = []
    for shot in request.shots:
        start, end = shot.start_sec, shot.end_sec
        cuts = observe_cuts(settings, path, source.file_sha256, start, end)
        boundaries = [start, *cuts, end]
        if category == "film" and cuts and not shot.keep_entire_window:
            start, end = max(zip(boundaries, boundaries[1:]), key=lambda pair: pair[1] - pair[0])
        ranges.append((start, end))
        next_time = cursor + end - start
        events.append(EditorialEvent(
            kind="camera", start=cursor, end=next_time,
            decision="Hold original composition", reason=shot.reason,
        ))
        observations.append({
            "window": [shot.start_sec, shot.end_sec],
            "estimated_cuts_sec": cuts,
            "selected_range": [start, end],
        })
        cursor = next_time

    timeline = GraphicsTimeline(
        source_ranges=ranges, plate_duration_sec=cursor, captions_override=[], editorial_events=events,
        caption_mode="single_word" if category == "podcast" else "none", hook_style="none", hook_duration_sec=0,
    )
    return {
        "category": category, "category_evidence": category_evidence, "concept": request.concept,
        "recommended_treatment": TREATMENTS[category], "timeline": timeline,
        "observations": observations,
        "unknown": ["subject identity", "emotional intent", "music phrasing"],
    }


def render_creative(settings: Settings, source: SourceMedia, request: CreativeRenderRequest) -> Path:
    path = permitted_source(source)
    timeline = request.timeline
    ranges = timeline.source_ranges
    duration = sum(end - start for start, end in ranges)
    if (
        not ranges or len(ranges) > 12 or not 0.5 <= duration <= 60
        or ranges[-1][1] > source.duration_sec or any(end - start < 0.25 for start, end in ranges)
    ):
        raise ValueError("Export requires up to 12 valid shots totaling 0.5 to 60 seconds.")
    if (
        timeline.assembly_mode != "source"
        or timeline.captions_override or timeline.caption_mode != "none" or timeline.hook_text
        or timeline.plate_offset_sec
        or any(event.kind != "camera" or event.motion or event.payload for event in timeline.editorial_events)
    ):
        raise ValueError("Local montage export supports original composition and shot selection. Use Studio for captioned or layered edits.")
    audio_start = request.audio_start_sec
    if request.audio == "continuous_source":
        if audio_start is None or audio_start + duration > source.duration_sec or not source.has_audio:
            raise ValueError("Choose a continuous audio range that fits inside the source.")
    elif audio_start is not None:
        raise ValueError("An audio start time requires continuous source audio.")

    if not _RENDER_SLOT.acquire(blocking=False):
        raise RuntimeError("A creative export is already running. Retry when it completes.")
    try:
        return _render(settings, source, path, request, duration)
    finally:
        _RENDER_SLOT.release()


def _render(settings, source, path, request, duration):
    probe = probe_media(path)
    if probe.is_hdr:
        raise ValueError("This export path requires SDR footage. Convert HDR to SDR in the existing editor first.")
    caps = _ffmpeg(settings)
    ffmpeg = caps.ffmpeg_path
    encode = build_ffmpeg_encoder_args(caps.video_encoder, quality_preset=request.quality)
    # Normalized geometry and frame rate keep concat stream-copy deterministic.
    height_limit = 540 if request.quality == "draft" else 1080
    width_limit = 960 if request.quality == "draft" else 1920
    scale = (
        f"scale=w='trunc(min({width_limit},min(ih,{height_limit})*dar)/2)*2':"
        "h='trunc(ow/dar/2)*2':out_color_matrix=bt709:out_range=tv,"
        "setsar=1,format=yuv420p"
    )
    fps = min(60.0, probe.fps or 30.0)
    timing = ["-r", f"{fps:.6f}"]
    settings.renders_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=settings.renders_dir, prefix=".creative-") as tmp:
        scratch = Path(tmp)
        parts = []
        for index, (start, end) in enumerate(request.timeline.source_ranges):
            part = scratch / f"part-{index:02d}.mp4"
            length = end - start
            args = [
                "-loglevel", "error", "-y", "-threads", "2", "-filter_threads", "1",
                "-ss", f"{start:.6f}", *_MEDIA_INPUT, "-i", str(path),
                "-map", "0:v:0", "-vf", scale, *timing, *encode,
                "-map_metadata", "-1", "-map_chapters", "-1",
            ]
            if request.audio == "shot_audio" and source.has_audio:
                fade = min(0.045, length / 4)
                args += [
                    "-map", "0:a:0", "-af",
                    f"aresample=48000:async=1:first_pts=0,apad,afade=d={fade},"
                    f"afade=t=out:st={length-fade:.6f}:d={fade}",
                    "-ac", "2", "-c:a", "aac", "-b:a", "192k",
                ]
            else:
                args += ["-an"]
            args += ["-t", f"{length:.6f}"]
            if request.timeline.assembly_mode == "sequence":
                args += ["-frames:v", str(round(length * fps))]
            args += [str(part)]
            if caps.video_encoder == "h264_videotoolbox":
                try:
                    _run(ffmpeg, ["-hwaccel", "videotoolbox", *args], scratch)
                except RuntimeError:
                    _run(ffmpeg, args, scratch)
            else:
                _run(ffmpeg, args, scratch)
            parts.append(part.name)

        concat = scratch / "shots.txt"
        # The list contains only filenames generated above, never source filenames.
        concat.write_text("".join(f"file {name}\n" for name in parts))
        with staged_file(settings.renders_dir, ".mp4") as stage:
            args = [
                "-loglevel", "error", "-y", "-protocol_whitelist", "file,pipe",
                "-f", "concat", "-safe", "1", "-i", str(concat),
            ]
            if request.audio == "continuous_source":
                fade = min(0.12, duration / 4)
                args += [
                    "-ss", f"{request.audio_start_sec:.6f}", *_MEDIA_INPUT, "-i", str(path),
                    "-map", "0:v:0", "-map", "1:a:0", "-af",
                    f"aresample=48000:async=1:first_pts=0,apad,afade=d={fade},"
                    f"afade=t=out:st={duration-fade:.6f}:d={fade}",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.6f}",
                ]
            else:
                args += ["-map", "0:v:0", "-map", "0:a:0?", "-c", "copy"]
            _run(ffmpeg, [*args, "-movflags", "+faststart", str(stage)], scratch)
            # A unique, completed output is visible only after the muxer succeeds.
            output = settings.renders_dir / f"creative-{source.id}-{stage.stem.removeprefix('.clipflow-')}.mp4"
            stage.replace(output)
    return output
