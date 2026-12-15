"""Versioned graphics decisions on the output clock of a clean Style Studio render."""
from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Word(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    word: str = Field(min_length=1, max_length=100)
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class MotionKeyframe(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    time: float = Field(ge=0)
    value: float
    easing: Literal["linear", "out_cubic", "in_out_cubic"] = "linear"


_TRACK_BOUNDS: dict[str, tuple[float, float]] = {
    "opacity": (0.0, 1.0),
    "reveal": (0.0, 1.0),
    "wipe": (0.0, 1.0),
    "x": (-0.5, 1.5),
    "y": (-0.5, 1.5),
    "scale": (0.5, 2.5),
    "blur_px": (0.0, 32.0),
}


class MotionTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    property: Literal["opacity", "reveal", "wipe", "x", "y", "scale", "blur_px"]
    keys: list[MotionKeyframe] = Field(min_length=1, max_length=48)

    @model_validator(mode="after")
    def validate_track(self):
        if any(a.time >= b.time for a, b in zip(self.keys, self.keys[1:])):
            raise ValueError("Keyframe times must increase.")
        lo, hi = _TRACK_BOUNDS[self.property]
        for k in self.keys:
            if not (lo <= k.value <= hi):
                raise ValueError(
                    f"Keyframe value {k.value} out of bounds [{lo}, {hi}] for property '{self.property}'."
                )
        return self

    def at(self, time: float) -> float:
        if time <= self.keys[0].time:
            return self.keys[0].value
        for left, right in zip(self.keys, self.keys[1:]):
            if time <= right.time:
                fraction = max(0.0, min(1.0, (time - left.time) / (right.time - left.time)))
                if right.easing == "out_cubic":
                    fraction = 1.0 - (1.0 - fraction) ** 3
                elif right.easing == "in_out_cubic":
                    fraction = (
                        4.0 * fraction ** 3
                        if fraction < 0.5
                        else 1.0 - ((-2.0 * fraction + 2.0) ** 3) / 2.0
                    )
                return left.value + (right.value - left.value) * fraction
        return self.keys[-1].value


class EditorialEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal[
        "narrative",
        "camera",
        "diagram",
        "color",
        "sound",
        "transition",
        "title",
        "depth_title",
        "ledger",
    ]
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    decision: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    motion: list[MotionTrack] = Field(default_factory=list, max_length=6)
    motion_offset: float = Field(default=0, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)


class GraphicsTimeline(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    version: Literal[1] = 1
    assembly_mode: Literal["source", "sequence"] = "source"
    # Source-clock spans in play order. ClipFlow silence removal can produce several.
    source_ranges: list[tuple[float, float]] = Field(default_factory=list, max_length=4000)
    # Offset/duration into the original clean plate for successive non-destructive trims.
    plate_offset_sec: float = Field(default=0, ge=0)
    plate_duration_sec: float | None = Field(default=None, gt=0)
    editorial_events: list[EditorialEvent] = Field(default_factory=list)
    captions_override: list[Word] = Field(max_length=4000)
    subtitle_style: str = Field(default="modern_podcast", max_length=48)
    caption_mode: str = Field(default="auto", max_length=24)
    hook_style: str = Field(default="animated_headline", max_length=32)
    font_family: str = Field(default="Inter", max_length=50)
    secondary_font_family: str = Field(default="Playfair Display", max_length=50)
    font_weight: int = Field(default=700, ge=100, le=900)
    letter_spacing: float = Field(default=0.0, ge=-4.0, le=16.0)
    line_spacing: float = Field(default=1.22, ge=0.85, le=2.0)
    subtitle_animation: str = Field(default="fade_rise", max_length=32)
    caption_auto_contrast: bool = True
    subtitle_font_size: int = Field(default=64, ge=20, le=120)
    subtitle_primary_color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    subtitle_highlight_color: str = Field(default="#ffe99c", pattern=r"^#[0-9a-fA-F]{6}$")
    hook_text: str = Field(default="", max_length=120)
    hook_duration_sec: float = Field(default=1.2, ge=0, le=8)
    subtitle_position_y_pct: float = Field(default=0.70, ge=.2, le=.9)
    wide_framing_mode: Literal["auto", "dual_stack", "editorial_stage", "kinetic_rack"] = "auto"
    transition_style: Literal["cut", "mask_wipe"] = "cut"
    strict_qc: bool = False

    @model_validator(mode="after")
    def ordered(self):
        end = 0.
        for a, b in self.source_ranges:
            lower_bound = end if self.assembly_mode == "source" else 0.0
            if not (math.isfinite(a) and math.isfinite(b) and lower_bound <= a < b):
                raise ValueError("Source ranges must be finite, ordered and non-overlapping.")
            end = b
        duration = sum(b-a for a,b in self.source_ranges)
        if self.source_ranges and self.plate_duration_sec and abs(duration-self.plate_duration_sec) > .005:
            raise ValueError("Source ranges disagree with the edited plate duration.")
        for event in self.editorial_events:
            if event.end <= event.start or (self.plate_duration_sec and event.end > self.plate_duration_sec + .001):
                raise ValueError("Editorial events must lie within the output duration.")
        prev = 0.0
        for word in self.captions_override:
            if word.start < prev or word.end <= word.start:
                raise ValueError("Caption words need ordered starts and positive durations.")
            prev = word.start
        return self

    def edit(self, command: str) -> GraphicsTimeline:
        """Each command returns a new validated revision; retain its parent for undo."""
        patch = {}
        if command.startswith("Set opening hook to "):
            patch["hook_text"] = command.removeprefix("Set opening hook to ").strip()
        elif command == "Remove opening hook":
            patch["hook_text"] = ""
        elif match := re.fullmatch(r"Move captions to (\d{1,2})%", command):
            patch["subtitle_position_y_pct"] = int(match[1]) / 100
        elif match := re.fullmatch(r"Keep ([0-9]+(?:\.[0-9]+)?) to ([0-9]+(?:\.[0-9]+)?) seconds", command):
            start, end = map(float, match.groups())
            if self.plate_duration_sec is None or not 0 <= start < end <= self.plate_duration_sec:
                raise ValueError("Keep range must lie inside a timeline with a known duration.")
            ranges = []
            cursor = 0.
            for a, b in self.source_ranges:
                lo, hi = max(cursor, start), min(cursor+b-a, end)
                if hi > lo:
                    ranges.append((a+lo-cursor, a+hi-cursor))
                cursor += b-a
            words = [dict(word=w.word, start=max(start,w.start)-start, end=min(end,w.end)-start)
                     for w in self.captions_override if min(end,w.end) > max(start,w.start)]
            events = [e.model_dump() | {"start": max(start,e.start)-start, "end": min(end,e.end)-start,
                                       "motion_offset": e.motion_offset + max(0,start-e.start)}
                      for e in self.editorial_events if min(end,e.end) > max(start,e.start)]
            patch.update(source_ranges=ranges, editorial_events=events, captions_override=words, plate_offset_sec=self.plate_offset_sec+start,
                         plate_duration_sec=end-start)
        else:
            raise ValueError("Use 'Set opening hook to …', 'Remove opening hook', 'Move captions to 70%', or 'Keep 1 to 4 seconds'.")
        return type(self).model_validate(self.model_dump() | patch)

    def studio_patch(self):
        if self.assembly_mode == "sequence":
            raise ValueError("Source sequences require the trailer renderer.")
        fields = self.model_dump(include={"captions_override", "hook_text", "hook_duration_sec"})
        fields["style_overrides"] = self.model_dump(include={"subtitle_position_y_pct", "font_family",
            "secondary_font_family", "font_weight", "subtitle_font_size", "subtitle_primary_color", "subtitle_highlight_color"})
        if self.source_ranges:
            fields.update(trim_start_sec=self.source_ranges[0][0], trim_end_sec=self.source_ranges[-1][1])
        return fields
