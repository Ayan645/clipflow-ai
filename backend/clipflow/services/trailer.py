"""Registered-source trailer assembly with measured music accents and authored story beats."""
from __future__ import annotations

import math
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field, model_validator

from clipflow.config import Settings
from clipflow.core.browser_graphics import render_environment
from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline
from clipflow.core.hardware import build_ffmpeg_encoder_args
from clipflow.core.trailer_accents import OpticalAccent, SFX_LENGTH, optical_windows, sound_samples
from clipflow.db.models import SourceMedia
from clipflow.services.creative import (
    _MEDIA_INPUT,
    _RENDER_SLOT,
    _ffmpeg,
    _render,
    _run,
    CreativeRenderRequest,
    ShotWindow,
    permitted_source,
)
from clipflow.services.ingestion import probe_media, staged_file


class TrailerShot(ShotWindow):
    snap_to_accent: bool = False
    beat_hit_db: float | None = Field(default=None, ge=-24, le=-6)

    @property
    def minimum_duration(self) -> float:
        return .25 if self.beat_hit_db is not None else .35


class SidePanel(BaseModel):
    """An independently timed portrait from the same authorized source."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    side: Literal["left", "right"]
    at: float = Field(ge=0)
    start_sec: float = Field(ge=0)
    duration: float = Field(ge=0.35, le=8)
    center_x: float = Field(default=0.5, ge=0, le=1)
    midtone_gamma: float = Field(default=1.0, ge=0.85, le=1.25)
    reason: str = Field(min_length=1, max_length=200)


class AudioBeat(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    at: float = Field(ge=0)
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)
    gain_db: float = Field(default=2.0, ge=-16, le=8)
    reason: str = Field(min_length=1, max_length=200)

    @property
    def duration(self) -> float:
        return self.end_sec - self.start_sec


class ScoreCue(AudioBeat):
    """A phrase on the output clock. A short attack preserves a return on a downbeat."""
    fade_in_sec: float = Field(default=0.25, ge=0.005, le=3)
    fade_out_sec: float = Field(default=0.25, ge=0.005, le=3)
    dialogue_duck_db: float = Field(default=18, ge=0, le=30)


class SourceSound(AudioBeat):
    music_duck_db: float = Field(default=0.0, ge=0, le=24)


class TrailerTitle(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    at: float = Field(ge=0)
    duration: float = Field(ge=0.8, le=8)
    text: str = Field(min_length=1, max_length=60)
    style: Literal["location", "title", "marquee"] = "title"
    placement: Literal["default", "lower_left"] = "default"
    reason: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def visible_lines(self):
        if self.style == "marquee" and (
            self.placement != "default" or len(self.text.splitlines()) not in (1, 2)
            or any(not line.strip() for line in self.text.splitlines())
        ):
            raise ValueError("Use one or two nonempty lines and centered placement for a marquee.")
        return self


class SoundAccent(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    at: float = Field(ge=0)
    kind: Literal["impact", "sweep", "whoosh", "film_burn", "swoosh", "projector",
                  "shutter", "pass_by", "footfall", "downbeat", "swell", "drum"]
    gain_db: float = Field(default=-14, ge=-36, le=-6)
    pan: float = Field(default=0, ge=-1, le=1)
    reason: str = Field(min_length=1, max_length=200)

    @property
    def duration(self) -> float:
        return SFX_LENGTH[self.kind]


class ExposureAccent(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    at: float = Field(ge=0)
    duration: float = Field(default=0.35, ge=0.2, le=0.8)
    strength: float = Field(default=0.033, ge=0.0, le=0.06)
    reason: str = Field(min_length=1, max_length=200)


class TrailerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    concept: str = Field(min_length=1, max_length=240)
    shots: list[TrailerShot] = Field(min_length=2, max_length=32)
    side_panels: list[SidePanel] = Field(default_factory=list, max_length=2)
    music_source_id: int = Field(gt=0)
    music: ScoreCue
    music_returns: list[ScoreCue] = Field(default_factory=list, max_length=3)
    dialogue: list[AudioBeat] = Field(default_factory=list, max_length=8)
    source_sound: list[SourceSound] = Field(default_factory=list, max_length=8)
    titles: list[TrailerTitle] = Field(default_factory=list, max_length=4)
    sound_effects: list[SoundAccent] = Field(default_factory=list, max_length=28)
    optical_effects: list[OpticalAccent] = Field(default_factory=list, max_length=10)
    exposure: list[ExposureAccent] = Field(default_factory=list, max_length=3)
    picture_fade_out_sec: float = Field(default=0, ge=0, le=2)
    midtone_gamma: float = Field(default=1.0, ge=0.85, le=1.25)
    quality: Literal["draft", "final"] = "draft"

    @property
    def score(self) -> list[ScoreCue]:
        return [self.music, *self.music_returns]


def music_accents(samples: np.ndarray, sample_rate: int = 16000) -> list[float]:
    """Return prominent spectral onsets. These are candidates, not beat or phrase labels."""
    size, hop = 512, 160
    if len(samples) < size * 2:
        return []
    windows = np.lib.stride_tricks.sliding_window_view(samples, size)[::hop]
    spectrum = np.abs(np.fft.rfft(windows * np.hanning(size), axis=1))
    # Low percussion and upper transients both contribute. Reduce steady vocals.
    bands = np.log1p(spectrum[:, :90])
    flux = np.maximum(0, np.diff(bands, axis=0)).mean(axis=1)
    flux[:4] = 0
    floor = np.percentile(flux, 84)
    candidates = np.flatnonzero((flux[1:-1] >= flux[:-2]) & (flux[1:-1] > flux[2:])) + 1
    selected = []
    for index in sorted(candidates.tolist(), key=lambda i: float(flux[i]), reverse=True):
        if flux[index] <= max(0.006, floor):
            break
        seconds = ((index + 1) * hop + size / 2) / sample_rate
        if all(abs(seconds - hit) > 0.23 for hit in selected):
            selected.append(seconds)
    return sorted(round(hit, 3) for hit in selected)


def _percussion_onset(pcm: np.ndarray, target: float) -> float | None:
    """Search only around an authored subdivision. Ignore sustained vocals and quiet beds."""
    rate, size, hop = 16000, 768, 64
    first = max(0, round((target-.08)*rate))
    part = pcm[first:round((target+.08)*rate)]
    if len(part) < size+4*hop:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(part, size)[::hop]
    band = np.abs(np.fft.rfft(frames * np.hanning(size), axis=1))[:, 135:365]
    flux = np.maximum(0, np.log1p(band[4:])-np.log1p(band[:-4])).mean(axis=1)
    peak = int(np.argmax(flux))
    if flux[peak] < max(.006, 1.2*np.median(flux)):
        return None
    return (first + (peak+2)*hop + size//2) / rate


def _observe_music(settings: Settings, path: Path, music: AudioBeat, targets: list[float]):
    caps = _ffmpeg(settings)
    with tempfile.TemporaryDirectory() as tmp:
        try:
            result = subprocess.run(
                [caps.ffmpeg_path, "-nostdin", "-v", "error", "-ss", f"{music.start_sec:.6f}",
                 "-t", f"{music.duration:.6f}", *_MEDIA_INPUT, "-i", str(path),
                 "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                env=render_environment(tmp), capture_output=True, check=True, timeout=30,
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            raise RuntimeError("Unable to read the selected soundtrack range.") from exc
    pcm = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.0
    hits = {}
    for target in targets:
        if music.at <= target < music.at + music.duration:
            onset = _percussion_onset(pcm, target - music.at)
            if onset is not None:
                hits[target] = music.at + onset
    return [round(music.at + hit, 3) for hit in music_accents(pcm)], hits


def _validate(source: SourceMedia, music_source: SourceMedia, request: TrailerRequest) -> float:
    lengths = [shot.end_sec - shot.start_sec for shot in request.shots]
    duration = sum(lengths)
    if (
        not 3 <= duration <= 65
        or any(not shot.minimum_duration-1e-7 <= length <= 20 for shot, length in zip(request.shots, lengths))
        or any(shot.end_sec > source.duration_sec for shot in request.shots)
    ):
        raise ValueError("Use shots of 0.35 to 20 seconds (0.25 for drum hits) and a total of 3 to 65 seconds.")
    if request.music_source_id != music_source.id or not music_source.has_audio:
        raise ValueError("Choose a registered music source containing audio.")
    if len({p.side for p in request.side_panels}) != len(request.side_panels):
        raise ValueError("Use at most one portrait on each side.")
    for panel in request.side_panels:
        if panel.start_sec + panel.duration > source.duration_sec or panel.at + panel.duration > duration + 1e-6:
            raise ValueError("Keep each side panel inside the source and the trailer.")
    last_end = 0.0
    for cue in request.score:
        if cue.at < last_end - 0.0001:
            raise ValueError("Music returns must be in playback order without overlaps.")
        last_end = cue.at + cue.duration
    for track, length in [*((cue, music_source.duration_sec) for cue in request.score),
                          *((cue, source.duration_sec) for cue in [*request.dialogue, *request.source_sound])]:
        if not 0.15 <= track.duration or track.end_sec > length or track.at + track.duration > duration + 0.06:
            raise ValueError("Audio ranges must fit both the media and the trailer.")
    if (request.dialogue or request.source_sound) and not source.has_audio:
        raise ValueError("Dialogue and source sound require audio in the film source.")
    if any(cue.at + cue.duration > duration + 1e-6 for cue in request.sound_effects):
        raise ValueError("Keep the full sound effect, including its tail, inside the trailer.")
    if sum(cue.duration for cue in request.optical_effects) > 6:
        raise ValueError("Limit optical effects to six seconds per trailer.")
    for events in (request.dialogue, request.source_sound, request.titles, request.exposure, request.optical_effects):
        end = 0.0
        for cue in sorted(events, key=lambda item: item.at):
            if cue.at < end - 0.0001 or cue.at + cue.duration > duration:
                raise ValueError("Keep each set of cues disjoint and inside the trailer duration.")
            end = cue.at + cue.duration
    return duration


def plan_trailer(settings: Settings, source: SourceMedia, music_source: SourceMedia, request: TrailerRequest) -> dict:
    permitted_source(source)
    music_path = permitted_source(music_source)
    _validate(source, music_source, request)
    fps = min(60.0, source.fps or 30.0)
    boundaries = [0.0]
    cursor = 0.0
    for shot in request.shots:
        cursor += shot.end_sec - shot.start_sec
        boundaries.append(round(cursor * fps) / fps)
    targets = [at for shot, at in zip(request.shots, boundaries) if shot.beat_hit_db is not None]
    accents, percussion = [], {}
    for cue in request.score:
        onsets, hits = _observe_music(settings, music_path, cue, targets)
        accents.extend(onsets)
        percussion.update(hits)
    snapped = []
    for index, shot in enumerate(request.shots[:-1], 1):
        following = request.shots[index]
        drum = following.beat_hit_db is not None
        if not drum and (not shot.snap_to_accent or not accents):
            continue
        original = boundaries[index]
        if any(cue.at - 0.35 <= original <= cue.at + cue.duration + 0.35 for cue in request.dialogue):
            continue
        # A splice or double exposure relies on the pictures on each side of its cut.
        if any(fx.at - .16 <= original <= fx.at + fx.duration + .16 for fx in request.optical_effects):
            continue
        # A quiet reaction or line between phrases must not drift into the song.
        phrase = next((cue for cue in request.score if cue.at <= original < cue.at + cue.duration), None)
        if phrase is None:
            continue
        nearest = percussion.get(original, original) if drum else min(
            (hit for hit in accents if phrase.at <= hit < phrase.at + phrase.duration),
            key=lambda hit: abs(original - hit), default=original)
        aligned = round(nearest * fps) / fps
        if (0 < abs(aligned - original) <= 0.16
                and aligned - boundaries[index-1] >= shot.minimum_duration
                and boundaries[index+1] - aligned >= following.minimum_duration
                and shot.start_sec + aligned - boundaries[index-1] <= source.duration_sec
                and request.shots[index].start_sec + boundaries[index+1] - aligned <= source.duration_sec):
            boundaries[index] = aligned
            snapped.append({"from": round(original, 3), "to": round(aligned, 3)})

    shots = []
    events = []
    for shot, start, end in zip(request.shots, boundaries, boundaries[1:]):
        length = end - start
        source_end = shot.start_sec + length
        # Frame quantization can add a fraction of a frame at the end of the file.
        valid_start = min(shot.start_sec, source.duration_sec - length)
        shots.append((valid_start, min(source_end, source.duration_sec)))
        events.append(EditorialEvent(kind="camera", start=start, end=end, decision="Cut", reason=shot.reason))
    total = boundaries[-1]

    def add(kind, decision, cue):
        if cue.at >= total:
            return
        events.append(EditorialEvent(
            kind=kind, decision=decision, start=cue.at, end=min(total, cue.at + cue.duration),
            reason=cue.reason, payload=cue.model_dump(),
        ))

    add("sound", "Music bed", request.music)
    for panel in request.side_panels:
        add("camera", f"Split screen · {panel.side}", panel)
    for cue in request.music_returns:
        add("sound", "Music return", cue)
    for cue in request.dialogue:
        add("sound", "Source dialogue with music ducking", cue)
    for cue in request.source_sound:
        add("sound", "Source ambience or practical effect", cue)
    for cue in request.titles:
        add("title", "Motion title", cue)
    for shot, at in zip(request.shots, boundaries):
        if shot.beat_hit_db is not None:
            add("sound", "Cut-synchronized drum", SoundAccent(
                at=at, kind="drum", gain_db=shot.beat_hit_db, reason=shot.reason,
            ))
    for cue in request.sound_effects:
        add("sound", f"Procedural {cue.kind}", cue)
    for cue in request.optical_effects:
        add("transition", f"Optical {cue.kind}", cue)
    for cue in request.exposure:
        add("color", "Exposure accent", cue)
    if request.midtone_gamma != 1.0:
        events.append(EditorialEvent(
            kind="color", decision="Midtone curve", start=0, end=total,
            reason="Adjust picture midtones before compositing titles, preserving video black and white.",
            payload={"gamma": request.midtone_gamma},
        ))

    timeline = GraphicsTimeline(
        assembly_mode="sequence", source_ranges=shots, plate_duration_sec=total,
        captions_override=[], caption_mode="none", hook_style="none", hook_duration_sec=0,
        editorial_events=sorted(events, key=lambda event: event.start),
    )
    return {"concept": request.concept, "timeline": timeline, "music_accents_sec": accents, "snapped_cuts": snapped}


def _marquee_layer(path: Path, line: str, width: int, height: int, fonts: Path, *,
                   kicker: bool, stacked: bool) -> None:
    """A tracked lead-in and a separate display face. Measure ink before fitting to the plate."""
    font = ImageFont.truetype(str(fonts / "Montserrat.ttf"), 220)
    font.set_variation_by_name("Bold" if kicker else "Black")
    spacing = 49 if kicker else -5
    # Retain the font's pair adjustments when adding tracking.
    pen = 0.0
    glyphs = []
    for i, char in enumerate(line):
        glyphs.append((round(pen), char))
        if i + 1 < len(line):
            pen += font.getlength(line[i:i+2]) - font.getlength(line[i+1]) + spacing
    mask = Image.new("L", (int(pen) + 560, 360))
    draw = ImageDraw.Draw(mask)
    for x, char in glyphs:
        draw.text((x+40, 260), char, font=font, anchor="ls", fill=255)
    bounds = mask.getbbox()
    if not bounds:
        raise ValueError("The title must contain visible letters.")
    mask = mask.crop(bounds)
    scale = min(width * (.45 if kicker else .77) / mask.width,
                height * (.044 if kicker else .155) / mask.height)
    mask = mask.resize((max(1, round(mask.width * scale)), max(1, round(mask.height * scale))),
                       Image.Resampling.LANCZOS)
    x = (width-mask.width)//2
    y = round(height*(.385 if kicker else .54 if stacked else .5) - mask.height/2)
    canvas = Image.new("RGBA", (width, height))
    depth = max(1, round(height * (.003 if kicker else .009)))
    for d in range(depth+1, 0, -1):
        canvas.paste((57, 22, 14, 220) if d > depth else (130, 47, 22, 255), (x, y+d), mask)
    canvas.paste((255, 241, 210, 255) if kicker else (255, 211, 125, 255), (x, y), mask)
    canvas.save(path)


def _title_sprite(path: Path, cue: TrailerTitle, width: int, height: int, fonts: Path) -> None:
    """Draw literal type from bundled fonts. Position and opacity animate in the compositor."""
    canvas = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(canvas)
    main = cue.style == "title"
    centered = main and cue.placement == "default"
    lines = cue.text.splitlines()[:2]
    if not any(line.strip() for line in lines):
        raise ValueError("A motion title needs visible text.")
    font_path = fonts / ("CormorantGaramond.ttf" if main else "BebasNeue-Regular.ttf")
    px = max(14, round(height * (0.125 if main else 0.082)))
    font = ImageFont.truetype(str(font_path), px)
    available = 0.85 if centered else 0.38 if main else 0.73
    fit = width * available / max(1, max(font.getlength(line) for line in lines))
    if fit < 1:
        px = max(10, int(px * fit))
        font = ImageFont.truetype(str(font_path), px)
    if main and b"Bold" in font.get_variation_names():
        font.set_variation_by_name("Bold")
    x = width // 2 if centered else round(width * 0.082)
    y = round(height * (0.59 if centered else 0.75))
    if centered:
        for row in range(round(height * 0.33), height):
            opacity = int(130 * math.sin(math.pi * (row - height * 0.33) / (height * 0.67)) ** 2)
            draw.line((0, row, width, row), fill=(13, 10, 11, opacity))
    anchor = "mm" if centered else "lm"
    for index, line in enumerate(lines):
        baseline = y + round(px * (index - (len(lines)-1) / 2) * 0.87)
        draw.text((x+1, baseline+2), line, font=font, fill=(20, 12, 7, 185), anchor=anchor)
        draw.text((x, baseline), line, font=font, fill=(250, 230, 187, 255), anchor=anchor)
    canvas.save(path)


def _accent_samples(cue: SoundAccent) -> np.ndarray:
    if cue.kind not in ("impact", "sweep"):
        return sound_samples(cue.kind)
    sample_rate = 48000
    time = np.arange(round(cue.duration * sample_rate)) / sample_rate
    rng = np.random.default_rng(278)
    noise = np.convolve(rng.normal(0, 1, len(time)), np.ones(18) / 18, mode="same")
    if cue.kind == "impact":
        core = np.sin(2 * np.pi * (45 * time + 4 * (1 - np.exp(-12 * time))))
        samples = (0.72 * core + 0.44 * noise) * np.exp(-10 * time) * np.minimum(1, time / .007)
    else:
        samples = noise * np.sin(np.pi * time / cue.duration) ** 2
    # Match the former mono-to-stereo mix coefficient.
    return np.column_stack((samples, samples)) / math.sqrt(2)


def _write_accents(path: Path, cues: list[SoundAccent]) -> None:
    """Sample-accurate stereo bus. Leave headroom for the sum until the master limiter."""
    rate = 48000
    count = max(round(cue.at*rate) + round(cue.duration*rate) for cue in cues)
    bus = np.zeros((count, 2), dtype="<f4")
    cache = {}
    for cue in cues:
        if cue.kind not in cache:
            cache[cue.kind] = _accent_samples(cue)
        stereo = cache[cue.kind]
        start = round(cue.at*rate)
        balance = np.sqrt([1-cue.pan, 1+cue.pan])
        bus[start:start+len(stereo)] += stereo * (10**(cue.gain_db/20)) * balance
    bus.tofile(path)


def _midtone(gamma: float) -> str:
    return f"lutyuv=y='16+219*pow(clip((val-16)/219,0,1),{1/gamma:.7f})'"


def _duck(dialogue: list[AudioBeat], source_sound: list[SourceSound], dialogue_db: float = 18.0) -> str:
    terms = []
    for cue, level in [*((cue, dialogue_db) for cue in dialogue),
                       *((cue, cue.music_duck_db) for cue in source_sound if cue.music_duck_db)]:
        start, end = cue.at, cue.at + cue.duration
        terms.append(f"{level:.2f}*max(0,min(1,min((t-{start-.16:.6f})/0.16,({end+.32:.6f}-t)/0.32)))")
    if not terms:
        return ""
    strongest = terms[0]
    for term in terms[1:]:
        strongest = f"max({strongest},{term})"
    return f"*pow(10,-({strongest})/20)"


def _finish(settings, source, film, music_path, request, timeline, picture, scratch):
    duration = timeline.plate_duration_sec
    caps = _ffmpeg(settings)
    probe = probe_media(picture)
    args = ["-loglevel", "error", "-y", "-filter_complex_threads", "1", "-i", str(picture)]
    filters = []
    video = "0:v"
    index = 1
    for raw, first, stop in optical_windows(picture, request.optical_effects, probe.fps, scratch):
        args += ["-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size",
                 f"{probe.width}x{probe.height}", "-framerate", f"{probe.fps:.6f}", "-i", str(raw)]
        filters.append(f"[{index}:v]setpts=PTS-STARTPTS+{first}/({probe.fps:.6f}*TB)[fx{index}]")
        filters.append(
            f"[{video}][fx{index}]overlay=enable='between(n,{first},{stop-1})':"
            f"eof_action=pass:repeatlast=0[optical{index}]"
        )
        video = f"optical{index}"
        index += 1
    for panel in request.side_panels:
        # Downscale serially so the compositor never needs three simultaneous 4K decoders.
        first = round(panel.at * probe.fps)
        stop = round((panel.at + panel.duration) * probe.fps)
        span = (stop - first) / probe.fps
        start = min(panel.start_sec, source.duration_sec - span)
        layer = GraphicsTimeline(
            assembly_mode="sequence", source_ranges=[(start, start + span)], plate_duration_sec=span,
            captions_override=[], caption_mode="none", hook_style="none", hook_duration_sec=0,
        )
        portrait = _render(settings, source, film, CreativeRenderRequest(
            timeline=layer, quality=request.quality, audio="silence",
        ), span)
        path = scratch / f"panel-{index}.mp4"
        try:
            portrait.replace(path)
        finally:
            portrait.unlink(missing_ok=True)
        args += ["-threads", "1", "-i", str(path)]
        width = 2 * (probe.width // 6)
        left = round((probe.width * panel.center_x - width / 2) / 2) * 2
        left = max(0, min(probe.width - width, left))
        dest = 0 if panel.side == "left" else probe.width - width
        edge = width - 2 if panel.side == "left" else 0
        grade = _midtone(panel.midtone_gamma) + "," if panel.midtone_gamma != 1 else ""
        filters.append(
            f"[{index}:v]crop={width}:ih:{left}:0,{grade}drawbox=x={edge}:y=0:w=2:h=ih:color=black:t=fill,"
            f"setpts=PTS-STARTPTS+{first}/({probe.fps:.6f}*TB)[p{index}]"
        )
        filters.append(
            f"[{video}][p{index}]overlay=x={dest}:y=0:enable='between(n,{first},{stop-1})'"
            f":eof_action=pass:repeatlast=0[split{index}]"
        )
        video = f"split{index}"
        index += 1
    if request.midtone_gamma != 1:
        # The sequence renderer supplies limited-range BT.709. Don't lift the letterbox.
        filters.append(f"[{video}]{_midtone(request.midtone_gamma)}[graded]")
        video = "graded"
    if request.exposure:
        pulse = "+".join(f"{cue.strength:.6f}*max(0,1-abs((t-{cue.at:.6f})/{cue.duration:.6f}))"
                         for cue in request.exposure)
        filters.append(f"[{video}]eq=brightness='{pulse}':eval=frame[vfx]")
        video = "vfx"
    layers = []
    for cue in request.titles:
        lines = cue.text.splitlines() if cue.style == "marquee" else [None]
        for row, line in enumerate(lines):
            layers.append((cue, line, row, len(lines)))
    for cue, line, row, count in layers:
        sprite = scratch / f"title-{index}.png"
        fonts = settings.base_dir / "assets" / "fonts"
        if line is not None:
            _marquee_layer(sprite, line.strip(), probe.width, probe.height, fonts,
                           kicker=row < count-1, stacked=count == 2)
        else:
            _title_sprite(sprite, cue, probe.width, probe.height, fonts)
        args += ["-framerate", f"{probe.fps:.6f}", "-i", str(sprite)]
        start, end = cue.at + row * min(.32, cue.duration / 4), cue.at + cue.duration
        hold = end - start
        attack = .34 if cue.style == "title" else .26
        filters.append(
            f"[{index}:v]loop=loop=-1:size=1:start=0,trim=duration={hold:.6f},format=rgba,"
            f"fade=t=in:st=0:d={attack}:alpha=1,"
            f"fade=t=out:st={hold-.26:.6f}:d=0.26:alpha=1,"
            f"setpts=PTS-STARTPTS+{start:.6f}/TB[title{index}]"
        )
        filters.append(
            f"[{video}][title{index}]overlay=x=0:y='{round(probe.height*.026)}*"
            f"pow(max(0,1-(t-{start:.6f})/{attack}),3)':"
            f"eof_action=pass:repeatlast=0:enable='between(t,{start:.6f},{end:.6f})'[video{index}]"
        )
        video = f"video{index}"
        index += 1
    if request.picture_fade_out_sec:
        fade = request.picture_fade_out_sec
        filters.append(f"[{video}]fade=t=out:st={duration-fade:.6f}:d={fade:.6f}[vfaded]")
        video = "vfaded"

    stems = []
    for cue, audio_path, role in [
        *((cue, music_path, "music") for cue in request.score),
        *((cue, film, "dialogue") for cue in request.dialogue),
        *((cue, film, "source_sound") for cue in request.source_sound),
    ]:
        args += ["-ss", f"{cue.start_sec:.6f}", "-t", f"{cue.duration:.6f}",
                 *_MEDIA_INPUT, "-i", str(audio_path)]
        # Apply ducking after delay so its time variable uses the output clock.
        if isinstance(cue, ScoreCue):
            attack = min(cue.duration / 3, cue.fade_in_sec)
            release = min(cue.duration / 3, cue.fade_out_sec)
        else:
            attack = release = min(cue.duration / 3, .055 if role == "dialogue" else .16)
        gain = 10 ** (cue.gain_db / 20)
        voice = (
            ",highpass=f=85,lowpass=f=9000,"
            "acompressor=threshold=0.04:ratio=3:attack=12:release=120:makeup=2.4"
        ) if role == "dialogue" else ""
        duck = _duck(request.dialogue, request.source_sound, cue.dialogue_duck_db) if role == "music" else ""
        label = f"audio{index}"
        filters.append(
            f"[{index}:a:0]aresample=48000,aformat=channel_layouts=stereo{voice},"
            f"afade=d={attack:.6f},afade=t=out:st={cue.duration-release:.6f}:d={release:.6f},"
            f"adelay={round(cue.at*1000)}:all=1,volume='{gain:.7f}{duck}':eval=frame[{label}]"
        )
        stems.append(f"[{label}]")
        index += 1
    # Mix the resolved timeline. Recalculating positions from the encoder's FPS can drift.
    effects = [SoundAccent.model_validate(event.payload) for event in timeline.editorial_events
               if event.kind == "sound" and event.payload.get("kind") in SFX_LENGTH]
    if effects:
        fx = scratch / "accents.f32le"
        _write_accents(fx, effects)
        args += ["-f", "f32le", "-ar", "48000", "-ac", "2", "-i", str(fx)]
        stems.append(f"[{index}:a]")
    filters.append(
        f"{''.join(stems)}amix=inputs={len(stems)}:normalize=0:duration=longest,"
        "alimiter=limit=0.85:level=0:latency=1,apad[aout]"
    )
    encode = build_ffmpeg_encoder_args(caps.video_encoder, quality_preset=request.quality)
    with staged_file(settings.renders_dir, ".mp4") as stage:
        _run(caps.ffmpeg_path, [
            *args, "-filter_complex", ";".join(filters), "-map", ("0:v" if video == "0:v" else f"[{video}]"),
            "-map", "[aout]", *(["-c:v", "copy"] if video == "0:v" else encode),
            "-c:a", "aac", "-b:a", "256k", "-t", f"{duration:.6f}", "-movflags", "+faststart", str(stage),
        ], scratch)
        output = settings.renders_dir / f"trailer-{source.id}-{stage.stem.removeprefix('.clipflow-')}.mp4"
        stage.replace(output)
    return output


def render_trailer(settings: Settings, source: SourceMedia, music_source: SourceMedia, request: TrailerRequest) -> Path:
    film = permitted_source(source)
    music = permitted_source(music_source)
    if not _RENDER_SLOT.acquire(blocking=False):
        raise RuntimeError("A creative export is already running. Retry when it completes.")
    try:
        plan = plan_trailer(settings, source, music_source, request)
        timeline = plan["timeline"]
        duration = timeline.plate_duration_sec
        settings.renders_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".clipflow-trailer-", dir=settings.renders_dir) as tmp:
            picture = _render(settings, source, film, CreativeRenderRequest(
                timeline=timeline, quality=request.quality, audio="silence",
            ), duration)
            try:
                return _finish(settings, source, film, music, request, timeline, picture, Path(tmp))
            finally:
                picture.unlink(missing_ok=True)
    finally:
        _RENDER_SLOT.release()
