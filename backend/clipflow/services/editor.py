from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass, replace
from contextlib import ExitStack, nullcontext
from tempfile import TemporaryDirectory, TemporaryFile
from functools import lru_cache
import gc
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
from subprocess import SubprocessError as _SubprocessError
from typing import Any, Callable
import wave

import cv2
import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from clipflow.config import Settings
from clipflow.core.browser_graphics import alpha_movie, browser_frames, render_environment
from clipflow.core.graphics_qc import caption_position, sample_faces
from clipflow.core.graphics_timeline import EditorialEvent, GraphicsTimeline
from clipflow.core.screen_reveal import PixelBox, ScreenReveal, paint_reveal, reveal_has_editorial_conflict
from clipflow.core.effects import EffectsConfig, EffectsProcessor, build_default_effects_for_style
from clipflow.core.hardware import build_ffmpeg_encoder_args, detect_hardware
from clipflow.core.dialogue_direction import plan_editorial_events
from clipflow.core.editorial_insert import CAPTION_LANE, blend_offer_support, plan_offer_support
from clipflow.core.motion_layers import (
    apply_mask_wipe,
    editorial_headline,
    headline_event,
    render_analytical_ledger,
    render_editorial_stage_header,
    render_numeric_counter_strip,
)
from clipflow.core.podcast_canvas import (
    _eval_camera_rack,
    _live_faces_at,
    apply_behind_subject_title,
    caption_lanes,
    compose_podcast,
    lock_camera_composition,
    shade_behind_glyphs,
)
from clipflow.core.portrait_reframe import (
    WidePortrait,
    compose_pillarbox_fit_frame,
    compose_wide_fit_frame,
    detect_corner_pip_and_screen_mode,
    detect_letterbox_bounds,
    detect_pillarboxed_insert_bounds,
    is_wide_graphic_slate,
    resolve_active_vertical_bounds,
)
from clipflow.core.podcast_director import PodcastShot, plan_podcast_camera_shots
from clipflow.core.sound_design import (
    SoundDesignConfig,
    ensure_sfx_wav,
    plan_sfx_events,
)
from clipflow.core.vox_graphics import VoxCalloutEvent, plan_vox_callouts, render_vox_callout_overlay
from clipflow.core.typography import (
    group_semantic_phrases,
    load_editorial_font,
    render_editorial_subtitle_strip,
    render_hook_overlay,
    repair_word_timings,
    sample_region_luminance,
)
from clipflow.db.database import DatabaseManager
from clipflow.db.models import (
    Campaign,
    Clip,
    EditingTemplate,
    DistributionJob,
    MomentCandidate,
    SourceMedia,
    TranscriptSegment,
)
from clipflow.services.ingestion import probe_media, staged_file, verify_source_file

logger = logging.getLogger("clipflow.editor")

FACE_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
)
FACE_DETECTOR_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite"
)


@dataclass(frozen=True)
class KeepSegment:
    src_start: float
    src_end: float
    out_start: float
    out_end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.src_end - self.src_start)


DEFAULT_TEMPLATES = [
    {
        "name": "Modern Podcast",
        "description": "Clean sans-serif editorial hierarchy with selective highlight emphasis, soft shadow, and zero distracting boxes.",
        "preset_category": "podcast",
        "framing_mode": "auto_layout",
        "smoothing_alpha": 0.14,
        "punch_in_zoom": True,
        "split_screen_enabled": True,
        "remove_silence": True,
        "min_silence_ms": 750,
        "silence_threshold_db": -38.0,
        "silence_pad_ms": 160,
        "subtitle_enabled": True,
        "subtitle_style": "modern_podcast",
        "subtitle_font_size": 56,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#D4F44B",
        "subtitle_position_y_pct": 0.74,
        "max_words_per_line": 4,
        "font_family": "Inter",
        "secondary_font_family": "Playfair Display",
        "font_weight": 600,
        "letter_spacing": 0.0,
        "line_spacing": 1.20,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("modern_podcast").to_dict()),
        "hook_style_default": "animated_headline",
        "hook_duration_default_sec": 2.5,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": True,
    },
    {
        "name": "Cinematic Editorial",
        "description": "Mixed sans lead-in + italic Cormorant serif centerpiece + tracked payoff, paired with subtle 35mm film grain & warm highlights.",
        "preset_category": "storytelling",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.11,
        "punch_in_zoom": True,
        "split_screen_enabled": False,
        "remove_silence": True,
        "min_silence_ms": 820,
        "silence_threshold_db": -39.0,
        "silence_pad_ms": 180,
        "subtitle_enabled": True,
        "subtitle_style": "cinematic_editorial",
        "subtitle_font_size": 56,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#EAB308",
        "subtitle_position_y_pct": 0.73,
        "max_words_per_line": 5,
        "font_family": "Inter",
        "secondary_font_family": "Cormorant Garamond",
        "font_weight": 500,
        "letter_spacing": 0.4,
        "line_spacing": 1.24,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("cinematic_editorial").to_dict()),
        "hook_style_default": "title_card",
        "hook_duration_default_sec": 2.8,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Documentary",
        "description": "Restrained DM Sans off-white typography with subtle 35mm texture, moody contrast, and natural pacing.",
        "preset_category": "storytelling",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.10,
        "punch_in_zoom": False,
        "split_screen_enabled": False,
        "remove_silence": False,
        "min_silence_ms": 950,
        "silence_threshold_db": -40.0,
        "silence_pad_ms": 200,
        "subtitle_enabled": True,
        "subtitle_style": "documentary",
        "subtitle_font_size": 50,
        "subtitle_primary_color": "#F1F5F9",
        "subtitle_highlight_color": "#E2E8F0",
        "subtitle_position_y_pct": 0.76,
        "max_words_per_line": 6,
        "font_family": "DM Sans",
        "secondary_font_family": "Cormorant Garamond",
        "font_weight": 500,
        "letter_spacing": 0.2,
        "line_spacing": 1.22,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("documentary").to_dict()),
        "hook_style_default": "animated_headline",
        "hook_duration_default_sec": 2.4,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Minimalist",
        "description": "Feather-light typography preserving source composition cleanly with zero visual clutter.",
        "preset_category": "business",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.10,
        "punch_in_zoom": False,
        "split_screen_enabled": False,
        "remove_silence": False,
        "min_silence_ms": 900,
        "silence_threshold_db": -40.0,
        "silence_pad_ms": 200,
        "subtitle_enabled": True,
        "subtitle_style": "minimalist",
        "subtitle_font_size": 48,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#FFFFFF",
        "subtitle_position_y_pct": 0.78,
        "max_words_per_line": 5,
        "font_family": "Inter",
        "secondary_font_family": "Playfair Display",
        "font_weight": 500,
        "letter_spacing": 0.0,
        "line_spacing": 1.20,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("minimalist").to_dict()),
        "hook_style_default": "none",
        "hook_duration_default_sec": 0.0,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Luxury Editorial",
        "description": "Wide-tracked eyebrow typography paired with italic Playfair serif headlines and tapered editorial underline.",
        "preset_category": "storytelling",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.10,
        "punch_in_zoom": False,
        "split_screen_enabled": False,
        "remove_silence": False,
        "min_silence_ms": 900,
        "silence_threshold_db": -40.0,
        "silence_pad_ms": 180,
        "subtitle_enabled": True,
        "subtitle_style": "luxury_editorial",
        "subtitle_font_size": 56,
        "subtitle_primary_color": "#F7F4ED",
        "subtitle_highlight_color": "#C24136",
        "subtitle_position_y_pct": 0.72,
        "max_words_per_line": 4,
        "font_family": "Montserrat",
        "secondary_font_family": "Playfair Display",
        "font_weight": 500,
        "letter_spacing": 1.5,
        "line_spacing": 1.24,
        "subtitle_animation": "underline_swipe",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("luxury_editorial").to_dict()),
        "hook_style_default": "title_card",
        "hook_duration_default_sec": 2.6,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Vintage Film",
        "description": "Warm parchment celluloid captions with authentic 16mm grain, optical halation, edge light leaks, and beat film burns.",
        "preset_category": "storytelling",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.12,
        "punch_in_zoom": True,
        "split_screen_enabled": False,
        "remove_silence": True,
        "min_silence_ms": 800,
        "silence_threshold_db": -38.0,
        "silence_pad_ms": 170,
        "subtitle_enabled": True,
        "subtitle_style": "vintage_film",
        "subtitle_font_size": 54,
        "subtitle_primary_color": "#D6C6A5",
        "subtitle_highlight_color": "#FAF3E3",
        "subtitle_position_y_pct": 0.74,
        "max_words_per_line": 4,
        "font_family": "DM Sans",
        "secondary_font_family": "Cormorant Garamond",
        "font_weight": 500,
        "letter_spacing": 1.0,
        "line_spacing": 1.24,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("vintage_film").to_dict()),
        "hook_style_default": "title_card",
        "hook_duration_default_sec": 2.8,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Vox Editorial",
        "description": "Explanatory journalism look: warm off-white craft paper callouts, amber/vermilion highlighter emphasis, DM Sans + Playfair serif.",
        "preset_category": "youtube_longform",
        "framing_mode": "auto_podcast_director",
        "smoothing_alpha": 0.14,
        "punch_in_zoom": True,
        "split_screen_enabled": False,
        "remove_silence": True,
        "min_silence_ms": 850,
        "silence_threshold_db": -39.0,
        "silence_pad_ms": 180,
        "subtitle_enabled": True,
        "subtitle_style": "vox_editorial",
        "subtitle_font_size": 58,
        "subtitle_primary_color": "#18181B",
        "subtitle_highlight_color": "#DC2626",
        "subtitle_position_y_pct": 0.72,
        "max_words_per_line": 3,
        "font_family": "DM Sans",
        "secondary_font_family": "Playfair Display",
        "font_weight": 700,
        "letter_spacing": 0.2,
        "line_spacing": 1.18,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": False,
        "effects_json": json.dumps(build_default_effects_for_style("documentary").to_dict()),
        "hook_style_default": "title_card",
        "hook_duration_default_sec": 2.4,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Streamer Reaction",
        "description": "High-impact coral-orange reaction captions with punchy scale easing and controlled onset motion blur.",
        "preset_category": "streamer_vod",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.22,
        "punch_in_zoom": True,
        "split_screen_enabled": True,
        "remove_silence": True,
        "min_silence_ms": 580,
        "silence_threshold_db": -35.0,
        "silence_pad_ms": 120,
        "subtitle_enabled": True,
        "subtitle_style": "streamer_reaction",
        "subtitle_font_size": 62,
        "subtitle_primary_color": "#FFFFFF",
        "subtitle_highlight_color": "#FF6B4A",
        "subtitle_position_y_pct": 0.72,
        "max_words_per_line": 3,
        "font_family": "Montserrat",
        "secondary_font_family": "Bebas Neue",
        "font_weight": 800,
        "letter_spacing": 0.4,
        "line_spacing": 1.15,
        "subtitle_animation": "pop_in",
        "caption_auto_contrast": False,
        "effects_json": json.dumps(build_default_effects_for_style("streamer_reaction").to_dict()),
        "hook_style_default": "animated_headline",
        "hook_duration_default_sec": 2.2,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Gaming VOD Split",
        "description": "Corner-facecam top + 16:9 gameplay bottom 9:16 split layout with HUD-safe frosted micro-scrim captions.",
        "preset_category": "gaming",
        "framing_mode": "gaming_facecam_top",
        "smoothing_alpha": 0.18,
        "punch_in_zoom": False,
        "split_screen_enabled": True,
        "remove_silence": True,
        "min_silence_ms": 620,
        "silence_threshold_db": -36.0,
        "silence_pad_ms": 130,
        "subtitle_enabled": True,
        "subtitle_style": "gaming",
        "subtitle_font_size": 54,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#22D3EE",
        "subtitle_position_y_pct": 0.76,
        "max_words_per_line": 3,
        "font_family": "Manrope",
        "secondary_font_family": "Bebas Neue",
        "font_weight": 700,
        "letter_spacing": 0.2,
        "line_spacing": 1.16,
        "subtitle_animation": "pop_in",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("gaming").to_dict()),
        "hook_style_default": "animated_headline",
        "hook_duration_default_sec": 2.3,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Kinetic Typography",
        "description": "Bebas Neue & Inter kinetic word-slide pacing for fast-talking breakdowns, debates, and hooks.",
        "preset_category": "entertainment",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.20,
        "punch_in_zoom": True,
        "split_screen_enabled": False,
        "remove_silence": True,
        "min_silence_ms": 600,
        "silence_threshold_db": -36.0,
        "silence_pad_ms": 130,
        "subtitle_enabled": True,
        "subtitle_style": "kinetic_typography",
        "subtitle_font_size": 64,
        "subtitle_primary_color": "#FFFFFF",
        "subtitle_highlight_color": "#EAB308",
        "subtitle_position_y_pct": 0.73,
        "max_words_per_line": 3,
        "font_family": "Bebas Neue",
        "secondary_font_family": "Inter",
        "font_weight": 700,
        "letter_spacing": 0.8,
        "line_spacing": 1.16,
        "subtitle_animation": "kinetic_slide",
        "caption_auto_contrast": False,
        "effects_json": json.dumps(build_default_effects_for_style("kinetic_typography").to_dict()),
        "hook_style_default": "animated_headline",
        "hook_duration_default_sec": 2.4,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Emotional Storytelling",
        "description": "Cormorant Garamond italic storytelling captions with gentle dissolve, warm Kodak glow, and tasteful beat film burns.",
        "preset_category": "storytelling",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.10,
        "punch_in_zoom": False,
        "split_screen_enabled": False,
        "remove_silence": False,
        "min_silence_ms": 900,
        "silence_threshold_db": -40.0,
        "silence_pad_ms": 200,
        "subtitle_enabled": True,
        "subtitle_style": "emotional_storytelling",
        "subtitle_font_size": 56,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#FDE68A",
        "subtitle_position_y_pct": 0.74,
        "max_words_per_line": 5,
        "font_family": "Cormorant Garamond",
        "secondary_font_family": "Inter",
        "font_weight": 500,
        "letter_spacing": 0.3,
        "line_spacing": 1.24,
        "subtitle_animation": "fade_rise",
        "caption_auto_contrast": True,
        "effects_json": json.dumps(build_default_effects_for_style("emotional_storytelling").to_dict()),
        "hook_style_default": "title_card",
        "hook_duration_default_sec": 3.0,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Dual-Speaker Podcast Split",
        "description": "Stacked 9:16 dual-speaker layout keeping both host and guest visible on screen simultaneously.",
        "preset_category": "podcast",
        "framing_mode": "split_screen",
        "smoothing_alpha": 0.12,
        "punch_in_zoom": False,
        "split_screen_enabled": True,
        "remove_silence": True,
        "min_silence_ms": 750,
        "silence_threshold_db": -38.0,
        "silence_pad_ms": 160,
        "subtitle_enabled": True,
        "subtitle_style": "minimal_bar",
        "subtitle_font_size": 50,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#FACC15",
        "subtitle_position_y_pct": 0.50,
        "max_words_per_line": 3,
        "font_family": "Inter",
        "secondary_font_family": "Playfair Display",
        "font_weight": 600,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Business & Founder Executive",
        "description": "Restrained editorial framing with zero distracting zooms, untouched natural pacing, and clean lower captions.",
        "preset_category": "business",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.10,
        "punch_in_zoom": False,
        "split_screen_enabled": False,
        "remove_silence": False,
        "min_silence_ms": 950,
        "silence_threshold_db": -40.0,
        "silence_pad_ms": 200,
        "subtitle_enabled": True,
        "subtitle_style": "clean_caption",
        "subtitle_font_size": 50,
        "subtitle_primary_color": "#F8FAFC",
        "subtitle_highlight_color": "#38BDF8",
        "subtitle_position_y_pct": 0.76,
        "max_words_per_line": 4,
        "font_family": "Inter",
        "secondary_font_family": "Playfair Display",
        "font_weight": 600,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "Tech & B-Roll Deep Dive",
        "description": "Sharp active-speaker typography tailored for product breakdowns and B-roll cutaways.",
        "preset_category": "tech",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.16,
        "punch_in_zoom": True,
        "split_screen_enabled": False,
        "remove_silence": True,
        "min_silence_ms": 680,
        "silence_threshold_db": -37.0,
        "silence_pad_ms": 140,
        "subtitle_enabled": True,
        "subtitle_style": "minimal_bar",
        "subtitle_font_size": 54,
        "subtitle_primary_color": "#F1F5F9",
        "subtitle_highlight_color": "#22D3EE",
        "subtitle_position_y_pct": 0.74,
        "max_words_per_line": 3,
        "font_family": "Manrope",
        "secondary_font_family": "Inter",
        "font_weight": 700,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_left",
        "loudnorm_enabled": True,
        "is_default": False,
    },
    {
        "name": "High-Retention Debate",
        "description": "Responsive interview switching on cuts, expressive reaction typography, conservative pause tightening.",
        "preset_category": "interview",
        "framing_mode": "active_speaker",
        "smoothing_alpha": 0.22,
        "punch_in_zoom": True,
        "split_screen_enabled": True,
        "remove_silence": True,
        "min_silence_ms": 600,
        "silence_threshold_db": -36.0,
        "silence_pad_ms": 130,
        "subtitle_enabled": True,
        "subtitle_style": "bold_pop",
        "subtitle_font_size": 62,
        "subtitle_primary_color": "#FFFFFF",
        "subtitle_highlight_color": "#38BDF8",
        "subtitle_position_y_pct": 0.71,
        "max_words_per_line": 2,
        "font_family": "Montserrat",
        "secondary_font_family": "Bebas Neue",
        "font_weight": 800,
        "show_disclosure_overlay": True,
        "disclosure_position": "top_center",
        "loudnorm_enabled": True,
        "is_default": False,
    },
]


DEFAULT_TEMPLATES.append({
    **DEFAULT_TEMPLATES[0], "name": "Studio Podcast", "is_default": False,
    "description": "Speaker-led portrait with bold timed words, protected branding and explanatory diagrams.",
    "framing_mode": "auto_podcast_director", "subtitle_style": "studio_podcast", "subtitle_font_size": 96,
    "max_words_per_line": 1, "font_family": "Montserrat", "font_weight": 800,
    "subtitle_highlight_color": "#FFFFFF", "subtitle_position_y_pct": .71,
    "punch_in_zoom": False, "hook_style_default": "none", "hook_duration_default_sec": 0.,
    "effects_json": "{}",
})


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 6:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha
    return 255, 255, 255, alpha


@dataclass(frozen=True)
class PlatformSafeZone:
    name: str
    top_px: int
    bottom_px: int
    left_px: int
    right_px: int


PLATFORM_SAFE_ZONES: dict[str, PlatformSafeZone] = {
    "youtube_shorts": PlatformSafeZone("youtube_shorts", top_px=120, bottom_px=380, left_px=56, right_px=150),
    "instagram_reels": PlatformSafeZone("instagram_reels", top_px=136, bottom_px=420, left_px=60, right_px=156),
    "tiktok": PlatformSafeZone("tiktok", top_px=130, bottom_px=400, left_px=56, right_px=150),
    "universal_vertical": PlatformSafeZone("universal_vertical", top_px=140, bottom_px=420, left_px=64, right_px=160),
}


def get_platform_safe_zone(platform: str | None) -> PlatformSafeZone:
    key = (platform or "universal_vertical").lower().strip()
    return PLATFORM_SAFE_ZONES.get(key, PLATFORM_SAFE_ZONES["universal_vertical"])


def _contains_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in text)


@lru_cache(maxsize=48)
def _load_font(size: int, devanagari: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    dev_candidates = [
        "/System/Library/Fonts/Kohinoor.ttc",
        "/System/Library/Fonts/Supplemental/Devanagari Sangam MN.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        "C:\\Windows\\Fonts\\NirmalaB.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    ]
    latin_candidates = [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:\\Windows\\Fonts\\arialbd.ttf",
        "C:\\Windows\\Fonts\\segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    candidates = (dev_candidates + latin_candidates) if devanagari else latin_candidates
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wav_rms_db(wav_path: Path | None, start_sec: float, end_sec: float) -> float:
    if wav_path is None or not wav_path.exists() or end_sec <= start_sec:
        return -20.0
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            start_frame = max(0, int(start_sec * rate))
            n_frames = max(1, int((end_sec - start_sec) * rate))
            wf.setpos(min(start_frame, wf.getnframes()))
            raw = wf.readframes(n_frames)
        if not raw:
            return -60.0
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
        rms = float(np.sqrt(np.mean(np.square(samples))) / 32768.0)
        if rms <= 1e-6:
            return -80.0
        return float(20.0 * np.log10(rms))
    except Exception:
        return -20.0


def _find_true_silent_subinterval(
    wav_path: Path | None,
    start_sec: float,
    end_sec: float,
    silence_threshold_db: float,
    min_cut_sec: float = 0.35,
    bin_sec: float = 0.1,
) -> tuple[float, float] | None:
    """Find the longest contiguous silent core inside [start_sec, end_sec] so speech tails aren't averaged out."""
    if end_sec - start_sec < min_cut_sec:
        return None
    if wav_path is None or not wav_path.exists():
        # Never cut unverified audio when cached WAV is unavailable (conservative rule)
        return None
    quiet_bins: list[tuple[float, float, bool]] = []
    t = start_sec
    while t + 0.05 < end_sec:
        t_next = min(end_sec, t + bin_sec)
        db = _wav_rms_db(wav_path, t, t_next)
        quiet_bins.append((t, t_next, db <= silence_threshold_db))
        t = t_next

    best_start = best_end = 0.0
    cur_start: float | None = None
    for b_start, b_end, is_quiet in quiet_bins:
        if is_quiet:
            if cur_start is None:
                cur_start = b_start
            if b_end - cur_start > best_end - best_start:
                best_start, best_end = cur_start, b_end
        else:
            cur_start = None
    if best_end - best_start >= min_cut_sec:
        return (best_start, best_end)
    return None


# A saved clip and its output-clock edits must always use the same cut planner.
# Unmarked clips retain the row-order planner; new clips pin their policy at creation.
_SOURCE_GAP_CLOCK = "source_union_v1"


def _source_word_gaps(words, source_time_order):
    if not source_time_order:
        for left, right in zip(words, words[1:]):
            yield left["end"], right["start"]
        return
    # Plan against the union of spoken source intervals, not transcript row order.
    # Never change the word list used for captions or any authored output cues.
    frontier = None
    for start, end in sorted((w["start"], w["end"]) for w in words):
        if frontier is not None and start > frontier:
            yield frontier, start
        frontier = end if frontier is None else max(frontier, end)


def compute_keep_segments(
    words: list[dict[str, Any]],
    wav_path: Path | None,
    trim_start: float,
    trim_end: float,
    *,
    remove_silence: bool = True,
    source_time_gaps: bool = False,
    min_silence_ms: int = 750,
    silence_threshold_db: float = -38.0,
    pad_ms: int = 160,
) -> tuple[list[KeepSegment], list[dict[str, Any]]]:
    """Conservatively remove long dead-air gaps while preserving speech padding and A/V/caption sync."""
    trim_start = max(0.0, float(trim_start))
    trim_end = float(trim_end)
    if trim_end <= trim_start:
        raise ValueError("Trim end must follow trim start.")
    clip_words = [
        {
            "word": str(w.get("word", "")).strip(),
            "start": max(trim_start, float(w["start"])),
            "end": max(max(trim_start, float(w["start"])), min(trim_end, float(w["end"]))),
        }
        for w in words
        if str(w.get("word", "")).strip()
        and max(float(w["end"]), float(w["start"])) >= trim_start + 0.01
        and float(w["start"]) < trim_end - 0.02
    ]

    if not remove_silence or not clip_words:
        seg = KeepSegment(trim_start, trim_end, 0.0, round(trim_end - trim_start, 4))
        remapped = [
            {
                "word": w["word"],
                "start": round(w["start"] - trim_start, 3),
                "end": round(w["end"] - trim_start, 3),
            }
            for w in clip_words
        ]
        if remapped:
            remapped = repair_word_timings(remapped, min_duration_sec=0.12, max_end_sec=seg.out_end)
        return [seg], remapped

    min_silence_sec = max(0.35, min_silence_ms / 1000.0)
    pad_sec = max(0.08, pad_ms / 1000.0)

    cuts: list[tuple[float, float]] = []
    # Check inter-word gaps conservatively using 100ms silent-core scanning
    for prior_end, next_start in _source_word_gaps(clip_words, source_time_gaps):
        gap = next_start - prior_end
        if gap >= min_silence_sec + (2.0 * pad_sec):
            cand_s = prior_end + pad_sec
            cand_e = next_start - pad_sec
            silent_core = _find_true_silent_subinterval(
                wav_path, cand_s, cand_e, silence_threshold_db, min_cut_sec=0.35
            )
            if silent_core is not None:
                cuts.append(silent_core)

    keep_ranges: list[tuple[float, float]] = []
    cursor = trim_start
    for cs, ce in cuts:
        if cs > cursor + 0.05:
            keep_ranges.append((cursor, cs))
        cursor = ce
    if trim_end > cursor + 0.05:
        keep_ranges.append((cursor, trim_end))

    if not keep_ranges:
        keep_ranges = [(trim_start, trim_end)]

    keep_segments: list[KeepSegment] = []
    out_cursor = 0.0
    for ks, ke in keep_ranges:
        dur = ke - ks
        keep_segments.append(KeepSegment(round(ks, 4), round(ke, 4), round(out_cursor, 4), round(out_cursor + dur, 4)))
        out_cursor += dur

    def _map_time(src_t: float) -> float:
        for ks in keep_segments:
            if src_t <= ks.src_start:
                return ks.out_start
            if ks.src_start <= src_t <= ks.src_end:
                return ks.out_start + (src_t - ks.src_start)
        return keep_segments[-1].out_end

    remapped_words: list[dict[str, Any]] = []
    for w in clip_words:
        s_out = round(_map_time(w["start"]), 3)
        e_out = round(min(keep_segments[-1].out_end, max(s_out, _map_time(w["end"]))), 3)
        remapped_words.append({"word": w["word"], "start": s_out, "end": e_out})

    if remapped_words:
        remapped_words = repair_word_timings(
            remapped_words,
            min_duration_sec=0.12,
            max_end_sec=keep_segments[-1].out_end,
        )
    return keep_segments, remapped_words


def _ensure_mediapipe_model(models_dir: Path, kind: str = "landmarker") -> Path | None:
    models_dir.mkdir(parents=True, exist_ok=True)
    if kind == "landmarker":
        target = models_dir / "face_landmarker.task"
        url = FACE_LANDMARKER_URL
    else:
        target = models_dir / "blaze_face_short_range.tflite"
        url = FACE_DETECTOR_URL

    if target.exists() and target.stat().st_size > 10000:
        return target

    try:
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            with staged_file(models_dir, ".tmp") as tmp:
                tmp.write_bytes(resp.content)
                tmp.replace(target)
        return target
    except Exception as exc:
        logger.warning("Could not download MediaPipe %s model (%s); falling back to OpenCV detector.", kind, exc)
        return None


def _map_src_cuts_to_out_times(
    scene_cuts: list[float],
    keep_segments: list[KeepSegment],
) -> list[float]:
    cut_out_times: list[float] = []
    for cut in scene_cuts:
        for ks in keep_segments:
            if ks.src_start < cut < ks.src_end:
                cut_out_times.append(round(ks.out_start + (cut - ks.src_start), 4))
                break
    return sorted(set(cut_out_times))


def _framing_cut_times(
    scene_cuts: list[float],
    keep_segments: list[KeepSegment],
    retained_cut_times: list[float],
    sample_dt: float,
) -> list[float]:
    """Carry an isolated, observed camera cut through an excision for crop interpolation only."""
    if not scene_cuts or len(keep_segments) < 2 or not np.isfinite(sample_dt) or sample_dt <= 0:
        return retained_cut_times
    source_cuts = sorted({cut for cut in scene_cuts if np.isfinite(cut)})
    visible = sorted(set(retained_cut_times))
    boundaries = set(visible)
    for outgoing, incoming in zip(keep_segments, keep_segments[1:]):
        seam = incoming.out_start
        # Don't jump to the far sample across an unsampled intermediate shot:
        # require a tracker interval in each adjacent keep and no nearby retained cut.
        if (outgoing.src_end >= incoming.src_start
                or outgoing.out_end - outgoing.out_start < sample_dt
                or incoming.out_end - incoming.out_start < sample_dt
                or bisect_right(visible, seam + sample_dt) != bisect_left(visible, seam - sample_dt)):
            continue
        # With no source cut, or a cutaway and return, don't invent a camera change.
        if bisect_right(source_cuts, incoming.src_start) - bisect_left(source_cuts, outgoing.src_end) == 1:
            boundaries.add(seam)
    return sorted(boundaries)


def interpolate_crop_center(
    cx_samples: list[float],
    cx_dt: float,
    t_out: float,
    cut_out_times: list[float],
    *,
    shot_centers: list[tuple[float, float, float]] | None = None,
) -> float:
    """Smooth cosine frame-level crop interpolation between sample points, snapping cleanly across cuts."""
    if shot_centers:
        for s_start, s_end, s_cx in shot_centers:
            if s_start - 1e-4 <= t_out < s_end - 1e-4:
                return float(s_cx)
    if not cx_samples:
        return 0.5
    if len(cx_samples) == 1 or cx_dt <= 0:
        return float(cx_samples[0])
    pos = max(0.0, t_out / cx_dt)
    idx0 = min(len(cx_samples) - 1, int(np.floor(pos)))
    idx1 = min(len(cx_samples) - 1, idx0 + 1)
    if idx0 == idx1:
        return float(cx_samples[idx0])

    t0 = idx0 * cx_dt
    t1 = idx1 * cx_dt
    for cut_t in cut_out_times:
        if t0 < cut_t <= t1:
            return float(cx_samples[idx0]) if t_out < cut_t else float(cx_samples[idx1])

    frac = max(0.0, min(1.0, pos - idx0))
    smooth_frac = 0.5 - 0.5 * float(np.cos(np.pi * frac))
    return float(cx_samples[idx0] + smooth_frac * (cx_samples[idx1] - cx_samples[idx0]))


def compute_punch_zoom_factor(
    t_out: float,
    cut_out_times: list[float],
    segment_cut_times: list[float],
    *,
    enabled: bool = True,
) -> float:
    """
    Restrained dynamic zoom:
    1) Subtle 1.00 <-> 1.045 alternation across silence/jump cuts so monologue cuts feel intentional.
    2) Gentle 1.0 -> 1.07 cosine push during long unbroken holds (>2.8s after last cut), resetting cleanly on cuts.
    """
    if not enabled:
        return 1.0
    seg_idx = sum(1 for c in segment_cut_times if t_out >= c - 1e-4)
    base_zoom = 1.045 if (seg_idx % 2 == 1) else 1.0
    all_cuts = sorted(set(cut_out_times) | set(segment_cut_times))
    last_cut = max((c for c in all_cuts if c <= t_out + 1e-4), default=0.0)
    elapsed = max(0.0, t_out - last_cut)
    if elapsed <= 2.8:
        return base_zoom
    push = min(1.0, (elapsed - 2.8) / 2.2)
    smooth_push = 0.5 - 0.5 * float(np.cos(np.pi * push))
    return min(1.09, base_zoom + 0.045 * smooth_push)


def _sample_letterbox_bounds(
    video_path: Path,
    timestamps_sec: list[float],
    *,
    max_width: int = 480,
) -> tuple[float, float] | None:
    """Sample a small set of source timestamps to detect consistent horizontal cinema letterbox bars."""
    if not timestamps_sec or not video_path.exists():
        return None
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    frames: list[np.ndarray] = []
    try:
        for ts in timestamps_sec:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(ts)) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            fh, fw = frame.shape[:2]
            if fw > max_width:
                scale = max_width / max(1, fw)
                frame = cv2.resize(frame, (max_width, max(2, int(fh * scale))), interpolation=cv2.INTER_AREA)
            frames.append(frame)
    finally:
        cap.release()
    return detect_letterbox_bounds(frames)


def _compose_dual_split_frame(
    frame: np.ndarray,
    left_cx: float,
    right_cx: float,
    target_w: int,
    target_h: int,
    letterbox_bounds: tuple[float, float] | None = None,
) -> np.ndarray:
    """Render stacked top/bottom 9:16 split-screen framing left speaker above right speaker with 4px divider."""
    y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds)
    active_frame = frame[y_top:y_bot] if (y_top > 0 or y_bot < frame.shape[0]) else frame
    src_h, src_w = active_frame.shape[:2]
    div_h = max(2, min(6, target_h // 400))
    top_h = (target_h - div_h) // 2
    bot_h = target_h - div_h - top_h

    def _crop_pane(cx_norm: float, out_h: int) -> np.ndarray:
        aspect = target_w / max(1, out_h)
        cw = min(src_w, max(2, int(round((src_h * aspect) / 2.0)) * 2))
        ch = min(src_h, max(2, int(round((cw / aspect) / 2.0)) * 2))
        x_center = int(round(max(0.0, min(1.0, cx_norm)) * src_w))
        x0 = max(0, min(src_w - cw, x_center - cw // 2))
        y0 = max(0, min(src_h - ch, int(round((src_h - ch) * 0.25))))
        sub = active_frame[y0 : y0 + ch, x0 : x0 + cw]
        return cv2.resize(sub, (target_w, out_h), interpolation=cv2.INTER_LINEAR)

    canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    canvas[:top_h] = _crop_pane(left_cx, top_h)
    canvas[top_h : top_h + div_h] = (26, 20, 15)  # Subtle dark slate divider (BGR #0f141a)
    canvas[top_h + div_h :] = _crop_pane(right_cx, bot_h)
    return canvas


def _compose_gaming_split_frame(
    frame: np.ndarray,
    facecam_box: tuple[float, float, float, float] | None,
    gameplay_cx: float,
    target_w: int,
    target_h: int,
    *,
    pip_rect: tuple[float, float, float, float] | None = None,
    screen_mode: str = "fill_center",
    letterbox_bounds: tuple[float, float] | None = None,
) -> np.ndarray:
    """Render 9:16 stacked PiP layout: corner facecam top, 16:9 screen/gameplay bottom."""
    src_h, src_w = frame.shape[:2]
    div_h = max(2, min(5, target_h // 400))
    top_frac = 0.315 if screen_mode == "fit_screen" else 0.34
    top_h = int(round((target_h - div_h) * top_frac))
    bot_h = target_h - div_h - top_h

    # Top pane: zoomed corner facecam (stay inside detected PiP rectangle when available)
    fcx, fcy, fw_n, fh_n = facecam_box if facecam_box is not None else (0.14, 0.22, 0.22, 0.28)
    cam_aspect = target_w / max(1, top_h)
    if pip_rect is not None:
        px0, py0, px1, py1 = pip_rect
        rx0 = max(0, min(src_w - 4, int(round(px0 * src_w))))
        ry0 = max(0, min(src_h - 4, int(round(py0 * src_h))))
        rx1 = max(rx0 + 4, min(src_w, int(round(px1 * src_w))))
        ry1 = max(ry0 + 4, min(src_h, int(round(py1 * src_h))))
        rw = rx1 - rx0
        rh = ry1 - ry0
        if rw / max(1, rh) >= cam_aspect:
            box_h_px = max(24, rh)
            box_w_px = min(rw, max(32, int(round(box_h_px * cam_aspect))))
        else:
            box_w_px = max(32, rw)
            box_h_px = min(rh, max(24, int(round(box_w_px / cam_aspect))))
        fx0 = max(rx0, min(rx1 - box_w_px, int(round(fcx * src_w)) - box_w_px // 2))
        fy0 = max(ry0, min(ry1 - box_h_px, int(round(fcy * src_h)) - box_h_px // 2))
    else:
        box_w_px = max(int(src_w * max(0.18, min(0.45, fw_n * 2.1))), int(src_h * 0.24 * cam_aspect))
        box_w_px = min(src_w, max(64, (box_w_px // 2) * 2))
        box_h_px = min(src_h, max(48, (int(round(box_w_px / cam_aspect)) // 2) * 2))
        fx0 = max(0, min(src_w - box_w_px, int(round(fcx * src_w)) - box_w_px // 2))
        fy0 = max(0, min(src_h - box_h_px, int(round(fcy * src_h)) - box_h_px // 2))
    top_crop = frame[fy0 : fy0 + box_h_px, fx0 : fx0 + box_w_px]
    top_pane = cv2.resize(top_crop, (target_w, top_h), interpolation=cv2.INTER_LINEAR)

    canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    canvas[:top_h] = top_pane
    canvas[top_h : top_h + div_h] = (34, 36, 42)

    if screen_mode == "fit_screen":
        # Preserve 100% of screen/slide width in a clean dark editorial matte with hook & caption margins
        y_top, y_bot = resolve_active_vertical_bounds(frame, letterbox_bounds)
        clean_frame = frame[y_top:y_bot, :]
        clean_h, clean_w = clean_frame.shape[:2]
        bot_pane = np.full((bot_h, target_w, 3), (14, 15, 19), dtype=np.uint8)
        slide_h = min(bot_h, max(2, int(round(target_w * clean_h / max(1, clean_w)))))
        slide = cv2.resize(clean_frame, (target_w, slide_h), interpolation=cv2.INTER_AREA)
        # Position slide at ~39.0% of total height (leaving ~7.2% header gap for opening hook & >7% bottom matte for captions)
        desired_y = int(round(target_h * 0.390)) - (top_h + div_h)
        py = max(0, min(max(0, bot_h - slide_h), desired_y))
        bot_pane[py : py + slide_h, :target_w] = slide
        cv2.line(bot_pane, (0, py), (target_w, py), (44, 48, 58), 1)
        cv2.line(bot_pane, (0, min(bot_h - 1, py + slide_h)), (target_w, min(bot_h - 1, py + slide_h)), (44, 48, 58), 1)
        canvas[top_h + div_h :] = bot_pane
        return canvas

    # Bottom pane: preserve central/active gameplay field cleanly without extreme cropping
    g_aspect = target_w / max(1, bot_h)
    gw = min(src_w, max(2, int(round((src_h * g_aspect) / 2.0)) * 2))
    gh = min(src_h, max(2, int(round((gw / g_aspect) / 2.0)) * 2))
    gx0 = max(0, min(src_w - gw, int(round(max(0.15, min(0.85, gameplay_cx)) * src_w)) - gw // 2))
    gy0 = max(0, min(src_h - gh, (src_h - gh) // 2))
    bot_crop = frame[gy0 : gy0 + gh, gx0 : gx0 + gw]
    bot_pane = cv2.resize(bot_crop, (target_w, bot_h), interpolation=cv2.INTER_LINEAR)
    canvas[top_h + div_h :] = bot_pane
    return canvas


def _compose_wide_twoshot_frame(
    frame: np.ndarray,
    target_w: int,
    target_h: int,
    crop_bottom_limit: float = 1.0,
    letterbox_bounds: tuple[float, float] | None = None,
) -> np.ndarray:
    """Present a full wide multi-speaker table shot gracefully inside 9:16 over blurred dark backdrop."""
    return compose_wide_fit_frame(
        frame,
        target_w,
        target_h,
        crop_bottom_limit=crop_bottom_limit,
        letterbox_bounds=letterbox_bounds,
        backdrop_gain=0.34,
        draw_hairline=True,
    )


def _frame_has_face_guard(frame: np.ndarray, haar_cascade: Any | None) -> bool:
    """Fast single-frame Haar check so live-action portraits are never misclassified as title slates."""
    if haar_cascade is None or haar_cascade.empty():
        return False
    h, w = frame.shape[:2]
    if w > 360:
        scale = 360.0 / w
        small = cv2.resize(frame, (360, max(2, int(round(h * scale)))), interpolation=cv2.INTER_AREA)
    else:
        small = frame
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    min_sz = max(20, small.shape[1] // 18)
    faces = haar_cascade.detectMultiScale(gray, 1.1, 4, minSize=(min_sz, min_sz))
    return len(faces) > 0


def _is_plausible_landscape_haar_face(
    cx: float,
    cy: float,
    fw_n: float,
    fh_n: float,
    frame_w: int,
    frame_h: int,
) -> bool:
    """Filter clothing prints, jersey numbers, hands, and lower-banner Haar false positives."""
    if fh_n < 0.085 or fh_n > 0.42 or fw_n > 0.35 or (fw_n * fh_n) < 0.006:
        return False
    if cy > 0.64:
        return False
    pix_aspect = (fw_n * max(1, frame_w)) / max(1.0, fh_n * max(1, frame_h))
    return 0.60 <= pix_aspect <= 1.65


def analyze_framing_timeline(
    video_path: Path,
    keep_segments: list[KeepSegment],
    scene_cuts: list[float],
    models_dir: Path,
    *,
    wav_path: Path | None = None,
    crop_mode: str = "auto_active_speaker",
    crop_x_bias: float = 0.0,
    smoothing_alpha: float = 0.14,
    sample_fps: float = 3.0,
    analysis_width: int = 480,
) -> dict[str, Any]:
    """
    Sample frames across keep_segments and return smoothed active-speaker centers AND
    left/right dual-speaker tracks so both active tracking and split-screen layouts work smoothly.
    """
    total_out_dur = keep_segments[-1].out_end if keep_segments else 1.0
    dt = 1.0 / max(1.0, sample_fps)
    n_samples = max(2, int(np.ceil(total_out_dur / dt)) + 1)

    def _out_to_src(t_out: float) -> float:
        for ks in keep_segments:
            # Match the frame writer: the incoming shot owns the shared output boundary.
            if ks.out_start <= t_out < ks.out_end:
                return ks.src_start + (t_out - ks.out_start)
        return keep_segments[-1].src_end

    if crop_mode in {"center", "left", "right", "custom"}:
        if crop_mode == "center":
            cx = [max(0.0, min(1.0, 0.5 + crop_x_bias * 0.35))] * n_samples
        elif crop_mode == "left":
            cx = [0.28] * n_samples
        elif crop_mode == "right":
            cx = [0.72] * n_samples
        else:
            cx = [max(0.0, min(1.0, 0.5 + crop_x_bias * 0.45))] * n_samples
        sample_ts = [_out_to_src(total_out_dur * f) for f in np.linspace(0.05, 0.95, 8)] if keep_segments else []
        lb_bounds = _sample_letterbox_bounds(video_path, sample_ts)
        return {
            "cx_samples": cx,
            "left_samples": [0.28] * n_samples,
            "right_samples": [0.72] * n_samples,
            "dual_speaker_ratio": 0.0,
            "letterbox_bounds": lb_bounds,
            "dt": dt,
        }

    landmarker = None
    detector = None
    haar = None

    lm_path: Path | None = None
    try:
        import mediapipe as mp
        from mediapipe.tasks import python as mp_tasks
        from mediapipe.tasks.python import vision

        lm_path = _ensure_mediapipe_model(models_dir, kind="landmarker")
        if lm_path is not None:
            opts = vision.FaceLandmarkerOptions(
                base_options=mp_tasks.BaseOptions(model_asset_path=str(lm_path)),
                running_mode=vision.RunningMode.IMAGE,
                num_faces=6,
                min_face_detection_confidence=0.45,
                min_face_presence_confidence=0.45,
                output_face_blendshapes=True,
            )
            landmarker = vision.FaceLandmarker.create_from_options(opts)
        else:
            det_path = _ensure_mediapipe_model(models_dir, kind="detector")
            if det_path is not None:
                opts = vision.FaceDetectorOptions(
                    base_options=mp_tasks.BaseOptions(model_asset_path=str(det_path)),
                    running_mode=vision.RunningMode.IMAGE,
                    min_detection_confidence=0.45,
                )
                detector = vision.FaceDetector.create_from_options(opts)
    except Exception as exc:
        logger.warning("MediaPipe initialization fallback to OpenCV: %s", exc)

    haar_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not haar_xml.exists():
        haar_xml = Path(cv2.__file__).parent / "data" / "haarcascade_frontalface_default.xml"
    if haar_xml.exists():
        haar = cv2.CascadeClassifier(str(haar_xml))
    haar_profile = None
    prof_xml = Path(cv2.data.haarcascades) / "haarcascade_profileface.xml"
    if not prof_xml.exists():
        prof_xml = Path(cv2.__file__).parent / "data" / "haarcascade_profileface.xml"
    if prof_xml.exists():
        haar_profile = cv2.CascadeClassifier(str(prof_xml))

    cap = cv2.VideoCapture(str(video_path))
    speaker_samples = []
    lb_frames: list[np.ndarray] = []
    lb_stride = max(1, n_samples // 16)
    raw_targets: list[tuple[float, float | None, tuple[float, float] | None]] = []
    haar_only_flags: list[bool] = []
    corner_face_boxes: list[tuple[float, float, float, float]] = []
    # Tracked face identities: list of (track_id, last_cx, last_lip_gap)
    prev_tracks: list[tuple[int, float, float]] = []
    next_track_id = 1
    active_track_id: int | None = None
    active_dwell = 0
    candidate_track_id: int | None = None
    candidate_streak = 0
    prev_gray_small: np.ndarray | None = None
    prev_gray_hi: np.ndarray | None = None
    shot_ids: list[int] = []
    short_shot_centers: list[tuple[float, float, float]] = []
    low_landmarker = None

    try:
        cur_shot_id = 0
        for i in range(n_samples):
            t_out = min(total_out_dur, i * dt)
            src_t = _out_to_src(t_out)
            if i > 0 and any(raw_targets[-1][0] < cut <= src_t for cut in scene_cuts):
                cur_shot_id += 1
            shot_ids.append(cur_shot_id)
            cap.set(cv2.CAP_PROP_POS_MSEC, src_t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                raw_targets.append((src_t, None, None))
                continue

            speech_active = True
            if wav_path is not None and wav_path.exists():
                speech_active = _wav_rms_db(wav_path, max(0.0, src_t - 0.15), src_t + 0.15) > -45.0

            fh, fw = frame.shape[:2]
            scale = min(1.0, float(analysis_width) / max(1, fw))
            if scale < 1.0:
                small = cv2.resize(frame, (int(fw * scale), max(2, int(fh * scale))), interpolation=cv2.INTER_AREA)
            else:
                small = frame
            if i % lb_stride == 0 and len(lb_frames) < 16:
                lb_frames.append(small)

            detected_cx: float | None = None
            detected_pair: tuple[float, float] | None = None
            sh, sw = small.shape[:2]

            measured_faces = []
            if landmarker is not None:
                import mediapipe as mp
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                res = landmarker.detect(mp_img)
                # A wide studio camera can make each face too small for the detector.
                # Inspect tiles at higher resolution when the whole-frame pass missed guests
                # or saw only two widely separated edge speakers across a group sofa.
                wide_pair_xs = sorted(float(np.mean([p.x for p in f])) for f in res.face_landmarks)
                has_wide_center_gap = (
                    len(wide_pair_xs) == 2 and (wide_pair_xs[1] - wide_pair_xs[0]) >= 0.45
                )
                need_hi_podcast = crop_mode == "auto_podcast_director" and (
                    len(res.face_landmarks) < 2 or has_wide_center_gap
                )
                need_hi_single = (
                    crop_mode in {"auto_active_speaker", "auto_layout", "single_speaker"}
                    and len(res.face_landmarks) == 0
                )
                if fw > 1.15 * fh and (need_hi_podcast or need_hi_single):
                    existing = list(wide_pair_xs)
                    hi_scale = min(1.0, (1280.0 if need_hi_podcast else 960.0) / max(1, fw))
                    rgb_hi = (
                        cv2.cvtColor(
                            cv2.resize(frame, (int(fw * hi_scale), max(2, int(fh * hi_scale))), interpolation=cv2.INTER_AREA),
                            cv2.COLOR_BGR2RGB,
                        )
                        if hi_scale < 1.0
                        else cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    )
                    hi_w = rgb_hi.shape[1]
                    tile_ranges = (
                        ((0, hi_w),)
                        if need_hi_single
                        else (
                            ((hi_w // 5, (4 * hi_w) // 5),)
                            if has_wide_center_gap
                            else ((0, hi_w // 2), (hi_w // 2, hi_w))
                        )
                    )
                    for left, right in tile_ranges:
                        tile = np.ascontiguousarray(rgb_hi[:, left:right])
                        local = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=tile))
                        for index, face in enumerate(local.face_landmarks):
                            for point in face:
                                point.x = (left + point.x * (right - left)) / hi_w
                            center = np.mean([point.x for point in face])
                            if all(abs(center - other) > 0.09 for other in existing):
                                existing.append(center)
                                res.face_landmarks.append(face)
                                if hasattr(res, "face_blendshapes") and getattr(local, "face_blendshapes", None) and index < len(local.face_blendshapes):
                                    res.face_blendshapes.append(local.face_blendshapes[index])
                candidates_frame: list[tuple[int, float, float, float]] = []  # (tid, cx, lip_gap, score)
                updated_tracks: list[tuple[int, float, float]] = []
                used_prev: set[int] = set()

                for f_idx, lms in enumerate(res.face_landmarks or []):
                    xs = [p.x for p in lms]
                    ys = [p.y for p in lms]
                    if not xs or not ys:
                        continue
                    face_cx = float((min(xs) + max(xs)) * 0.5)
                    face_cy = float((min(ys) + max(ys)) * 0.5)
                    face_w = max(0.04, float(max(xs) - min(xs)))
                    face_h = max(0.05, float(max(ys) - min(ys)))
                    face_area = float(face_w * face_h)
                    if face_area <= 0.09 and (face_cx < 0.34 or face_cx > 0.66) and (face_cy < 0.38 or face_cy > 0.62):
                        corner_face_boxes.append((face_cx, face_cy, face_w, face_h))
                    lip_gap = abs(lms[13].y - lms[14].y) / face_h if len(lms) > 14 else 0.0

                    # Nearest-neighbor spatial identity matching
                    best_match: tuple[int, float, float] | None = None
                    best_dist = 0.16
                    for tr in prev_tracks:
                        if tr[0] in used_prev:
                            continue
                        dist = abs(tr[1] - face_cx)
                        if dist < best_dist:
                            best_dist = dist
                            best_match = tr
                    if best_match is not None:
                        tid, _, prev_lip = best_match
                        used_prev.add(tid)
                    else:
                        tid = next_track_id
                        next_track_id += 1
                        prev_lip = lip_gap

                    lip_delta = abs(lip_gap - prev_lip)
                    jaw_open = 0.0
                    if res.face_blendshapes and f_idx < len(res.face_blendshapes):
                        for cat in res.face_blendshapes[f_idx]:
                            if cat.category_name == "jawOpen":
                                jaw_open = float(cat.score)
                                break

                    measured_faces.append((face_cx, face_cy, face_h, lip_delta + jaw_open*.35))
                    mouth_weight = 1.0 if speech_active else 0.2
                    speaker_score = (
                        mouth_weight * (lip_delta * 4.2 + jaw_open * 1.8 + lip_gap * 1.1)
                        + face_area * 0.6
                    )
                    candidates_frame.append((tid, face_cx, lip_gap, speaker_score))
                    updated_tracks.append((tid, face_cx, lip_gap))

                prev_tracks = updated_tracks
                if candidates_frame:
                    # Capture left/right pair when 2+ separated speakers appear simultaneously
                    xs_sorted = sorted(c[1] for c in candidates_frame)
                    if len(xs_sorted) >= 2 and (xs_sorted[-1] - xs_sorted[0]) >= 0.22:
                        detected_pair = (float(xs_sorted[0]), float(xs_sorted[-1]))
                    # Dwell hysteresis prevents rapid camera ping-pong on brief nods or silent frames
                    top_tid, top_cx, _, top_score = max(candidates_frame, key=lambda c: c[3])
                    cur_entry = next((c for c in candidates_frame if c[0] == active_track_id), None)
                    if cur_entry is None:
                        active_track_id = top_tid
                        active_dwell = 1
                        candidate_track_id = None
                        candidate_streak = 0
                        detected_cx = top_cx
                    elif top_tid == active_track_id or top_score <= cur_entry[3] * 1.25:
                        active_dwell += 1
                        candidate_track_id = None
                        candidate_streak = 0
                        detected_cx = cur_entry[1]
                    else:
                        if candidate_track_id == top_tid:
                            candidate_streak += 1
                        else:
                            candidate_track_id = top_tid
                            candidate_streak = 1
                        if candidate_streak >= 2 or active_dwell < 2:
                            active_track_id = top_tid
                            active_dwell = 1
                            candidate_track_id = None
                            candidate_streak = 0
                            detected_cx = top_cx
                        else:
                            active_dwell += 1
                            detected_cx = cur_entry[1]

            elif detector is not None:
                import mediapipe as mp
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                res = detector.detect(mp_img)
                best_area = -1.0
                det_xs: list[float] = []
                for det in res.detections or []:
                    bb = det.bounding_box
                    cx = (bb.origin_x + bb.width * 0.5) / max(1, sw)
                    cy = (bb.origin_y + bb.height * 0.5) / max(1, sh)
                    fw_n = bb.width / max(1, sw)
                    fh_n = bb.height / max(1, sh)
                    det_xs.append(float(cx))
                    area = fw_n * fh_n
                    if area <= 0.09 and (cx < 0.34 or cx > 0.66) and (cy < 0.38 or cy > 0.62):
                        corner_face_boxes.append((float(cx), float(cy), float(fw_n), float(fh_n)))
                    if area > best_area:
                        best_area = area
                        detected_cx = float(cx)
                det_xs.sort()
                if len(det_xs) >= 2 and (det_xs[-1] - det_xs[0]) >= 0.22:
                    detected_pair = (det_xs[0], det_xs[-1])

            mp_detected_cx = detected_cx is not None
            if (
                crop_mode in {"auto_podcast_director", "auto_active_speaker", "auto_layout", "single_speaker"}
                and fw > 1.15 * fh
                and len(measured_faces) < 2
                and (haar is not None or haar_profile is not None)
            ):
                hi_w = min(fw, 960)
                hi_h = max(2, int(round(fh * hi_w / max(1, fw))))
                gray_hi = cv2.cvtColor(
                    frame if hi_w == fw else cv2.resize(frame, (hi_w, hi_h), interpolation=cv2.INTER_AREA),
                    cv2.COLOR_BGR2GRAY,
                )
                min_sz = max(32, hi_w // 26)
                cand_haar: list[tuple[int, int, int, int]] = []
                if haar is not None and not (hasattr(haar, "empty") and haar.empty()):
                    for (fx, fy, fbw, fbh) in haar.detectMultiScale(gray_hi, scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)):
                        cand_haar.append((int(fx), int(fy), int(fbw), int(fbh)))
                if haar_profile is not None and not (hasattr(haar_profile, "empty") and haar_profile.empty()):
                    for (fx, fy, fbw, fbh) in haar_profile.detectMultiScale(gray_hi, scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)):
                        cand_haar.append((int(fx), int(fy), int(fbw), int(fbh)))
                    for (fx, fy, fbw, fbh) in haar_profile.detectMultiScale(cv2.flip(gray_hi, 1), scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)):
                        cand_haar.append((int(hi_w - fx - fbw), int(fy), int(fbw), int(fbh)))
                existing_xs = [f[0] for f in measured_faces]
                for (fx, fy, fbw, fbh) in cand_haar:
                    cx = (fx + fbw * 0.5) / max(1, hi_w)
                    cy = (fy + fbh * 0.5) / max(1, hi_h)
                    fw_n = fbw / max(1, hi_w)
                    fh_n = fbh / max(1, hi_h)
                    if not _is_plausible_landscape_haar_face(cx, cy, fw_n, fh_n, hi_w, hi_h):
                        continue
                    if not all(abs(cx - ox) > 0.14 for ox in existing_xs):
                        continue
                    motion = 0.0
                    if prev_gray_hi is not None and prev_gray_hi.shape == gray_hi.shape:
                        my0 = fy + int(fbh * 0.55)
                        my1 = min(hi_h, fy + fbh)
                        mx0 = fx + int(fbw * 0.2)
                        mx1 = min(hi_w, fx + int(fbw * 0.8))
                        if my1 > my0 and mx1 > mx0:
                            diff = np.abs(
                                gray_hi[my0:my1, mx0:mx1].astype(np.int16)
                                - prev_gray_hi[my0:my1, mx0:mx1].astype(np.int16)
                            )
                            motion = float(np.mean(diff)) / 255.0
                    measured_faces.append((float(cx), float(cy), float(fh_n), float(motion)))
                    existing_xs.append(float(cx))
                prev_gray_hi = gray_hi
                if len(measured_faces) >= 2:
                    xs_m = sorted(f[0] for f in measured_faces)
                    if (xs_m[-1] - xs_m[0]) >= 0.22:
                        detected_pair = (float(xs_m[0]), float(xs_m[-1]))
                    if detected_cx is None:
                        prev_valid_cx = next((t_cx for _, t_cx, _ in reversed(raw_targets) if t_cx is not None), None)
                        best_f = max(
                            measured_faces,
                            key=lambda f: f[3] * 2.0 + f[2] + (0.06 if (prev_valid_cx is not None and abs(f[0] - prev_valid_cx) < 0.18) else 0.0),
                        )
                        detected_cx = float(best_f[0])
                elif detected_cx is None and measured_faces:
                    detected_cx = float(measured_faces[0][0])

            if detected_cx is None and haar is not None:
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                if sw < analysis_width:
                    gray = cv2.resize(gray, (analysis_width, max(2, sh * analysis_width // sw)))
                sh, sw = gray.shape
                faces = haar.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
                best_score = -1.0
                haar_xs: list[float] = []
                for (fx, fy, fbw, fbh) in faces:
                    cx = (fx + fbw * 0.5) / max(1, sw)
                    cy = (fy + fbh * 0.5) / max(1, sh)
                    fw_n = fbw / max(1, sw)
                    fh_n = fbh / max(1, sh)
                    area = fw_n * fh_n
                    if fw > 1.15 * fh:
                        if not _is_plausible_landscape_haar_face(cx, cy, fw_n, fh_n, sw, sh):
                            continue
                    elif fh_n < 0.085 or area < 0.006:
                        continue
                    haar_xs.append(float(cx))
                    if area <= 0.09 and (cx < 0.34 or cx > 0.66) and (cy < 0.38 or cy > 0.62):
                        corner_face_boxes.append((float(cx), float(cy), float(fw_n), float(fh_n)))
                    motion = 0.0
                    if prev_gray_small is not None and prev_gray_small.shape == gray.shape:
                        my0 = fy + int(fbh * 0.55)
                        my1 = min(sh, fy + fbh)
                        mx0 = fx + int(fbw * 0.2)
                        mx1 = min(sw, fx + int(fbw * 0.8))
                        if my1 > my0 and mx1 > mx0:
                            diff = np.abs(
                                gray[my0:my1, mx0:mx1].astype(np.int16)
                                - prev_gray_small[my0:my1, mx0:mx1].astype(np.int16)
                            )
                            motion = float(np.mean(diff)) / 255.0
                    score = (motion * (3.0 if speech_active else 0.5)) + area
                    if score > best_score:
                        best_score = score
                        detected_cx = float(cx)
                haar_xs.sort()
                if len(haar_xs) >= 2 and (haar_xs[-1] - haar_xs[0]) >= 0.22:
                    detected_pair = (haar_xs[0], haar_xs[-1])
                prev_gray_small = gray

            if detected_cx is not None:
                detected_cx = max(0.0, min(1.0, detected_cx + crop_x_bias * 0.25))
            speaker_samples.append((t_out, speech_active if wav_path and wav_path.exists() else None, sorted(measured_faces)))
            raw_targets.append((src_t, detected_cx, detected_pair))
            haar_only_flags.append((detected_cx is not None) and (not mp_detected_cx))

        # Recover tilted/laughing faces on reaction shots where the primary pass found zero faces
        missed_shots: dict[int, list[int]] = {}
        shot_has_face: set[int] = set()
        for idx_s, ((_, t_cx, _), sid) in enumerate(zip(raw_targets, shot_ids)):
            if t_cx is not None:
                shot_has_face.add(sid)
            else:
                missed_shots.setdefault(sid, []).append(idx_s)
        empty_shot_indices = [
            idx_s for sid, idxs in missed_shots.items() if sid not in shot_has_face for idx_s in idxs
        ]

        def _detect_low_conf_face(frame_bgr: np.ndarray) -> tuple[float, float, float] | None:
            nonlocal low_landmarker
            if landmarker is None or lm_path is None:
                return None
            import mediapipe as mp
            from mediapipe.tasks import python as mp_tasks
            from mediapipe.tasks.python import vision

            if low_landmarker is None:
                opts_lo = vision.FaceLandmarkerOptions(
                    base_options=mp_tasks.BaseOptions(model_asset_path=str(lm_path)),
                    running_mode=vision.RunningMode.IMAGE,
                    num_faces=4,
                    min_face_detection_confidence=0.20,
                    min_face_presence_confidence=0.20,
                )
                low_landmarker = vision.FaceLandmarker.create_from_options(opts_lo)
            fh_l, fw_l = frame_bgr.shape[:2]
            sc = min(1.0, float(max(analysis_width, 640)) / max(1, fw_l))
            sm = cv2.resize(frame_bgr, (int(fw_l * sc), max(2, int(fh_l * sc))), interpolation=cv2.INTER_AREA) if sc < 1.0 else frame_bgr
            rgb_l = cv2.cvtColor(sm, cv2.COLOR_BGR2RGB)
            res_l = low_landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_l))
            best: tuple[float, float, float] | None = None
            best_area = 0.0
            for lms in (res_l.face_landmarks or []):
                xs = [p.x for p in lms]
                ys = [p.y for p in lms]
                if not xs or not ys:
                    continue
                f_w = max(0.04, float(max(xs) - min(xs)))
                f_h = max(0.05, float(max(ys) - min(ys)))
                if f_h < 0.085 or (f_w * f_h) < 0.006:
                    continue
                if (f_w * f_h) > best_area:
                    best_area = f_w * f_h
                    best = (float((min(xs) + max(xs)) * 0.5), float((min(ys) + max(ys)) * 0.5), f_h)
            return best

        for idx_s in empty_shot_indices:
            src_t_m, _, pair_m = raw_targets[idx_s]
            cap.set(cv2.CAP_PROP_POS_MSEC, src_t_m * 1000.0)
            ok_m, frame_m = cap.read()
            if not ok_m or frame_m is None:
                continue
            found = _detect_low_conf_face(frame_m)
            if found is not None:
                f_cx = max(0.0, min(1.0, found[0] + crop_x_bias * 0.25))
                raw_targets[idx_s] = (src_t_m, f_cx, pair_m)
                haar_only_flags[idx_s] = False
                if idx_s < len(speaker_samples):
                    t_m, sp_m, faces_m = speaker_samples[idx_s]
                    speaker_samples[idx_s] = (t_m, sp_m, sorted(list(faces_m) + [(found[0], found[1], found[2], 0.0)]))

        # Sample brief retained shots (< dt) that fell strictly between uniform grid timestamps
        out_cuts = _map_src_cuts_to_out_times(scene_cuts, keep_segments)
        out_bounds = sorted(set(
            [0.0, round(total_out_dur, 4)]
            + [round(ks.out_start, 4) for ks in keep_segments[1:]]
            + out_cuts
        ))
        sample_out_ts = [min(total_out_dur, i * dt) for i in range(n_samples)]
        for s_a, s_b in zip(out_bounds, out_bounds[1:]):
            if 0.12 <= (s_b - s_a) < dt * 1.05 and not any(s_a - 1e-4 <= st < s_b - 1e-4 for st in sample_out_ts):
                mid_src = _out_to_src((s_a + s_b) * 0.5)
                cap.set(cv2.CAP_PROP_POS_MSEC, mid_src * 1000.0)
                ok_sh, frame_sh = cap.read()
                if not ok_sh or frame_sh is None:
                    continue
                sh_cx: float | None = None
                if landmarker is not None:
                    import mediapipe as mp
                    fh_s, fw_s = frame_sh.shape[:2]
                    sc_s = min(1.0, float(analysis_width) / max(1, fw_s))
                    sm_s = cv2.resize(frame_sh, (int(fw_s * sc_s), max(2, int(fh_s * sc_s))), interpolation=cv2.INTER_AREA) if sc_s < 1.0 else frame_sh
                    res_s = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(sm_s, cv2.COLOR_BGR2RGB)))
                    best_sh_area = 0.0
                    for lms in (res_s.face_landmarks or []):
                        xs = [p.x for p in lms]
                        ys = [p.y for p in lms]
                        if not xs or not ys:
                            continue
                        area_s = max(0.04, float(max(xs) - min(xs))) * max(0.05, float(max(ys) - min(ys)))
                        if area_s > best_sh_area:
                            best_sh_area = area_s
                            sh_cx = float((min(xs) + max(xs)) * 0.5)
                if sh_cx is None:
                    found_sh = _detect_low_conf_face(frame_sh)
                    if found_sh is not None:
                        sh_cx = found_sh[0]
                if sh_cx is not None:
                    short_shot_centers.append((s_a, s_b, round(max(0.0, min(1.0, sh_cx + crop_x_bias * 0.25)), 4)))
    finally:
        cap.release()
        if low_landmarker is not None:
            low_landmarker.close()
        if landmarker is not None:
            landmarker.close()
        if detector is not None:
            detector.close()
        gc.collect()

    default_cx = max(0.0, min(1.0, 0.5 + crop_x_bias * 0.35))
    smoothed: list[float] = []
    left_samples: list[float] = []
    right_samples: list[float] = []
    current_cx = next((cx for _, cx, _ in raw_targets if cx is not None), default_cx)
    first_pair = next((p for _, _, p in raw_targets if p is not None), (0.28, 0.72))
    cur_left, cur_right = first_pair
    dual_frames = 0
    prev_src_t = raw_targets[0][0] if raw_targets else 0.0
    max_step = max(0.03, 0.22 * dt)

    has_any_face = any(cx is not None for _, cx, _ in raw_targets)
    haar_jump_cx: float | None = None
    haar_jump_streak = 0
    for idx_t, (src_t, target_cx, pair) in enumerate(raw_targets):
        crossed_cut = idx_t > 0 and any(prev_src_t < cut <= src_t for cut in scene_cuts)
        eff_target_cx = target_cx
        is_haar_only = haar_only_flags[idx_t] if idx_t < len(haar_only_flags) else False
        if crossed_cut and eff_target_cx is None and idx_t < len(shot_ids):
            cur_sid = shot_ids[idx_t]
            eff_target_cx = next(
                (raw_targets[j][1] for j in range(idx_t + 1, len(raw_targets)) if shot_ids[j] == cur_sid and raw_targets[j][1] is not None),
                None,
            )
            is_haar_only = False
        if eff_target_cx is not None:
            if crossed_cut:
                current_cx = eff_target_cx
                haar_jump_cx = None
                haar_jump_streak = 0
            elif is_haar_only and abs(eff_target_cx - current_cx) > (0.14 if has_any_face else 0.24):
                if haar_jump_cx is not None and abs(eff_target_cx - haar_jump_cx) <= 0.16:
                    haar_jump_streak += 1
                else:
                    haar_jump_cx = eff_target_cx
                    haar_jump_streak = 1
                if haar_jump_streak >= 2:
                    current_cx = eff_target_cx
                    haar_jump_cx = None
                    haar_jump_streak = 0
            elif abs(eff_target_cx - current_cx) > 0.02:
                haar_jump_cx = None
                haar_jump_streak = 0
                gap = abs(eff_target_cx - current_cx)
                if not is_haar_only and gap >= 0.28:
                    current_cx = eff_target_cx
                else:
                    eff_alpha = max(smoothing_alpha, 0.32) if (not is_haar_only and gap >= 0.12) else smoothing_alpha
                    eff_step = max(max_step, 0.38 * dt) if (not is_haar_only and gap >= 0.12) else max_step
                    delta = eff_alpha * (eff_target_cx - current_cx)
                    delta = max(-eff_step, min(eff_step, delta))
                    current_cx = current_cx + delta
        elif not has_any_face:
            current_cx = current_cx + (smoothing_alpha * 0.25) * (default_cx - current_cx)

        if pair is not None:
            dual_frames += 1
            if crossed_cut:
                cur_left, cur_right = pair
            else:
                cur_left += min(max_step, max(-max_step, smoothing_alpha * (pair[0] - cur_left)))
                cur_right += min(max_step, max(-max_step, smoothing_alpha * (pair[1] - cur_right)))

        smoothed.append(round(max(0.0, min(1.0, current_cx)), 4))
        left_samples.append(round(max(0.05, min(0.95, cur_left)), 4))
        right_samples.append(round(max(0.05, min(0.95, cur_right)), 4))
        prev_src_t = src_t

    facecam_box: tuple[float, float, float, float] | None = None
    if len(corner_face_boxes) >= max(2, len(raw_targets) // 5):
        facecam_box = (
            float(np.median([b[0] for b in corner_face_boxes])),
            float(np.median([b[1] for b in corner_face_boxes])),
            float(np.median([b[2] for b in corner_face_boxes])),
            float(np.median([b[3] for b in corner_face_boxes])),
        )
    pip_info = (
        detect_corner_pip_and_screen_mode(lb_frames, corner_face_boxes)
        if facecam_box is not None
        else {"is_pip": False, "pip_rect": None, "screen_mode": "fill_center"}
    )

    return {
        "speaker_samples": speaker_samples,
        "face_present_samples": [cx is not None for _, cx, _ in raw_targets],
        "cx_samples": smoothed,
        "left_samples": left_samples,
        "right_samples": right_samples,
        "dual_speaker_ratio": round(dual_frames / max(1, len(raw_targets)), 3),
        "facecam_box": facecam_box,
        "short_shot_centers": short_shot_centers,
        "pip_confirmed": bool(pip_info["is_pip"]),
        "pip_rect": pip_info["pip_rect"],
        "pip_screen_mode": str(pip_info["screen_mode"]),
        "letterbox_bounds": detect_letterbox_bounds(lb_frames),
        "dt": dt,
    }


def analyze_active_speaker_centers(
    video_path: Path,
    keep_segments: list[KeepSegment],
    scene_cuts: list[float],
    models_dir: Path,
    *,
    wav_path: Path | None = None,
    crop_mode: str = "auto_active_speaker",
    crop_x_bias: float = 0.0,
    smoothing_alpha: float = 0.14,
    sample_fps: float = 3.0,
    analysis_width: int = 480,
    include_framing: bool = False,
) -> tuple[list[float], float] | dict[str, Any]:
    res = analyze_framing_timeline(
        video_path,
        keep_segments,
        scene_cuts,
        models_dir,
        wav_path=wav_path,
        crop_mode=crop_mode,
        crop_x_bias=crop_x_bias,
        smoothing_alpha=smoothing_alpha,
        sample_fps=sample_fps,
        analysis_width=analysis_width,
    )
    if include_framing:
        return res
    return res["cx_samples"], res["dt"]


def _group_word_chunks(
    words: list[dict[str, Any]],
    max_words: int = 3,
    style: str = "modern_podcast",
    caption_mode: str = "auto",
) -> list[dict[str, Any]]:
    return group_semantic_phrases(words, style=style, max_words=max_words, caption_mode=caption_mode)


Overlay = tuple[int, int, np.ndarray, np.ndarray]


def _prepare_cached_overlay(rgba: Image.Image) -> Overlay:
    """Convert PIL RGBA image into pre-multiplied BGR uint16 + inverse alpha for fast NEON compositing."""
    box = rgba.getbbox() or (0, 0, 1, 1)
    arr = np.array(rgba.crop(box), dtype=np.uint8)
    bgr = arr[:, :, [2, 1, 0]].astype(np.uint16)
    alpha = arr[:, :, 3:4].astype(np.uint16)
    fg_premul = bgr * alpha
    inv_alpha = 255 - alpha
    return box[0], box[1], fg_premul, inv_alpha


def _blend(canvas: np.ndarray, overlay: Overlay, y_offset: int = 0) -> None:
    x, y, fg, inv = overlay
    y += y_offset
    h, w = fg.shape[:2]
    roi = canvas[y:y+h, x:x+w]
    roi[:] = (roi.astype(np.uint16) * inv + fg) // 255


_EMPHASIS_WORDS = {
    "secret", "truth", "never", "always", "mistake", "warning", "free", "proof",
    "growth", "profit", "revenue", "million", "billion", "crore", "lakh",
    "stop", "fastest", "biggest", "shocking", "exposed", "myth", "sach", "raaz",
}


def _is_emphasis_token(word: str, campaign_terms: set[str] | None = None) -> bool:
    clean = re.sub(r"[^A-Za-z0-9%$₹]+", "", word).lower()
    if not clean:
        return False
    if any(ch.isdigit() or ch in "%$₹" for ch in word):
        return True
    if clean in _EMPHASIS_WORDS:
        return True
    if campaign_terms and clean in campaign_terms:
        return True
    return False


def _scale_safe_zone(safe_zone: PlatformSafeZone, scale_factor: float) -> PlatformSafeZone:
    if scale_factor == 1.0:
        return safe_zone
    return PlatformSafeZone(
        name=safe_zone.name,
        top_px=max(12, int(round(safe_zone.top_px * scale_factor))),
        bottom_px=max(24, int(round(safe_zone.bottom_px * scale_factor))),
        left_px=max(12, int(round(safe_zone.left_px * scale_factor))),
        right_px=max(24, int(round(safe_zone.right_px * scale_factor))),
    )


def _render_top_overlay_strip(
    width: int,
    disclosure_text: str | None,
    brand_badge_text: str | None,
    position: str = "top_left",
    safe_zone: PlatformSafeZone | None = None,
    scale_factor: float = 1.0,
) -> Overlay | None:
    if not disclosure_text and not brand_badge_text:
        return None
    sz = _scale_safe_zone(safe_zone or PLATFORM_SAFE_ZONES["universal_vertical"], scale_factor)
    strip_h = sz.top_px + max(48, int(round(95 * scale_factor)))
    img = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    label_parts = [p for p in (brand_badge_text, disclosure_text) if p]
    text = "  •  ".join(label_parts)
    font = _load_font(max(12, int(round(26 * scale_factor))), devanagari=_contains_devanagari(text))

    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x = max(8, int(round(20 * scale_factor)))
    pad_y = max(4, int(round(10 * scale_factor)))
    safe_avail_w = max(int(round(240 * scale_factor)), width - sz.left_px - sz.right_px)
    pill_w = min(safe_avail_w, tw + pad_x * 2)
    pill_h = th + pad_y * 2

    if position == "top_center":
        x0 = sz.left_px + max(0, (safe_avail_w - pill_w) // 2)
    else:
        x0 = sz.left_px
    y0 = sz.top_px
    draw.rounded_rectangle(
        [x0, y0, x0 + pill_w, y0 + pill_h],
        radius=max(6, int(round(16 * scale_factor))),
        fill=(12, 16, 24, 185),
        outline=(255, 255, 255, 70),
        width=max(1, int(round(2 * scale_factor))),
    )
    draw.text((x0 + pad_x, y0 + pad_y - 1), text, font=font, fill=(248, 250, 252, 242))
    return _prepare_cached_overlay(img)


SINGLE_WORD_STYLES = frozenset(
    {
        "studio_podcast",
        "modern_podcast",
        "cinematic_editorial",
        "emotional_storytelling",
        "luxury_editorial",
        "documentary",
        "minimalist",
        "kinetic_typography",
        "streamer_reaction",
        "gaming",
    }
)


def _render_source_attribution_overlay(
    width: int,
    attribution_text: str | None,
    safe_zone: PlatformSafeZone | None = None,
    scale_factor: float = 1.0,
) -> Overlay | None:
    text = (attribution_text or "").strip()
    if not text:
        return None
    sz = _scale_safe_zone(safe_zone or PLATFORM_SAFE_ZONES["universal_vertical"], scale_factor)
    font_sz = max(11, int(round(24 * scale_factor)))
    font = load_editorial_font("Inter", font_sz, weight=600, devanagari=_contains_devanagari(text))
    y0 = max(sz.top_px + int(round(8 * scale_factor)), int(round(112 * scale_factor)))
    min_x = max(sz.left_px, int(round(72 * scale_factor)))
    max_x = min(int(round(990 * scale_factor)), width - min_x)
    if max_x <= min_x + 40:
        max_x = max(min_x + 40, width - sz.left_px)
    img = Image.new("RGBA", (width, y0 + font_sz * 2 + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    while font_sz > 11 and tw > (max_x - min_x):
        font_sz = max(11, int(round(font_sz * 0.88)))
        font = load_editorial_font("Inter", font_sz, weight=600, devanagari=_contains_devanagari(text))
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
    x0 = max(min_x, max_x - tw)
    alpha = int(round(255 * 0.78))
    off = max(1, int(round(1.0 * scale_factor)))
    draw.text((x0 + off, y0 + off), text, font=font, fill=(8, 10, 14, 160))
    draw.text((x0, y0), text, font=font, fill=(248, 246, 240, alpha))
    return _prepare_cached_overlay(img)


def _resolve_behind_face_box(
    podcast_plan: dict[str, Any] | None,
    active_shot: PodcastShot | None,
    t_out: float,
    wide_framing_mode: str,
) -> tuple[float, float, float] | None:
    if podcast_plan is None:
        return None
    live_f = _live_faces_at(podcast_plan, t_out)
    cand_faces = live_f if live_f else (podcast_plan.get("face_centers") or [])
    if not cand_faces:
        return None
    if active_shot is not None and active_shot.shot_type != "wide_twoshot":
        chosen = min(cand_faces, key=lambda f: abs(float(f[0]) - float(active_shot.cx)))
        return (0.5, 0.395, max(0.275, float(chosen[2])))
    if active_shot is not None and wide_framing_mode == "kinetic_rack":
        rack_x, rack_scale, _ = _eval_camera_rack(podcast_plan, active_shot, t_out, 1.0)
        chosen = min(cand_faces, key=lambda f: abs(float(f[0]) - rack_x))
        rel_x = 0.5 + (float(chosen[0]) - rack_x) * (16.0 / 9.0) * max(0.5, rack_scale)
        return (max(0.1, min(0.9, rel_x)), float(chosen[1]), float(chosen[2]))
    chosen = min(cand_faces, key=lambda f: abs(float(f[0]) - 0.5))
    return (float(chosen[0]), float(chosen[1]), float(chosen[2]))


def _subtitle_luma_bounds(
    y0: int, y1: int, x0: int, x1: int, *, is_single_word: bool
) -> tuple[int, int, int, int]:
    """Focus background luminance sampling onto the centered glyph band for single-word captions."""
    if not is_single_word:
        return y0, y1, x0, x1
    band_cx = (x0 + x1) // 2
    half_w = max(24, (x1 - x0) // 6)
    pad_v = max(4, (y1 - y0) // 4)
    ny0, ny1 = (y0 + pad_v, y1 - pad_v) if (y1 - y0) > pad_v * 2 else (y0, y1)
    return ny0, ny1, band_cx - half_w, band_cx + half_w


def _render_subtitle_strip(
    width: int,
    strip_h: int,
    chunk_words: list[dict[str, Any]],
    active_word_idx: int,
    style: str,
    font_size: int,
    primary_color: str,
    highlight_color: str,
    safe_zone: PlatformSafeZone | None = None,
    scale_factor: float = 1.0,
    emphasis_terms: set[str] | None = None,
    font_family: str = "Inter",
    secondary_font_family: str = "Playfair Display",
    font_weight: int = 600,
    letter_spacing: float = 0.0,
    line_spacing: float = 1.22,
    subtitle_animation: str = "fade_rise",
    anim_progress: float = 1.0,
    bg_luminance: float = 60.0,
    auto_contrast: bool = True,
) -> Overlay:
    sz = _scale_safe_zone(safe_zone or PLATFORM_SAFE_ZONES["universal_vertical"], scale_factor)
    img, _ = render_editorial_subtitle_strip(
        width,
        strip_h,
        chunk_words,
        active_word_idx,
        style,
        font_size,
        primary_color,
        highlight_color,
        safe_left=sz.left_px,
        safe_right=max(sz.left_px + int(round(240 * scale_factor)), width - sz.right_px),
        scale_factor=scale_factor,
        emphasis_terms=emphasis_terms,
        font_family=font_family,
        secondary_font_family=secondary_font_family,
        font_weight=font_weight,
        letter_spacing=letter_spacing,
        line_spacing=line_spacing,
        subtitle_animation=subtitle_animation,
        anim_progress=anim_progress,
        bg_luminance=bg_luminance,
        auto_contrast=auto_contrast,
    )
    return _prepare_cached_overlay(img)


class EditorService:
    """Module 4: Hardware-accelerated vertical reframing, active speaker tracking, captions, and templates."""

    def __init__(self, db: DatabaseManager, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.seed_default_templates()

    @staticmethod
    def guard_distribution_edit(session, clip_id: int) -> None:
        active = session.scalar(select(DistributionJob.id).where(
            DistributionJob.clip_id == clip_id, DistributionJob.status == "publishing",
        ).limit(1))
        if active is not None:
            raise ValueError("Wait for the active distribution job before changing this clip.")

    def seed_default_templates(self) -> None:
        with self.db.session() as session:
            # Upgrade legacy default yellow-karaoke template seamlessly if user DB already has it
            legacy_def = session.scalar(
                select(EditingTemplate).where(
                    EditingTemplate.name == "Clean Podcast Vertical",
                    EditingTemplate.subtitle_style == "karaoke_pill",
                )
            )
            modern_exists = session.scalar(
                select(EditingTemplate.id).where(EditingTemplate.name == "Modern Podcast").limit(1)
            )
            if legacy_def is not None and modern_exists is None:
                modern_spec = DEFAULT_TEMPLATES[0]
                for k, v in modern_spec.items():
                    if hasattr(legacy_def, k):
                        setattr(legacy_def, k, v)
                session.flush()

            existing_names = set(session.scalars(select(EditingTemplate.name)).all())
            has_any_default = session.scalar(
                select(EditingTemplate.id).where(EditingTemplate.is_default.is_(True)).limit(1)
            )
            for tpl in DEFAULT_TEMPLATES:
                if tpl["name"] in existing_names:
                    continue
                payload = dict(tpl)
                if has_any_default is not None:
                    payload["is_default"] = False
                session.add(EditingTemplate(**payload))

    def list_templates(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.scalars(select(EditingTemplate).order_by(EditingTemplate.is_default.desc(), EditingTemplate.id.asc())).all()
            return [self.serialize_template(t) for t in rows]

    @staticmethod
    def serialize_template(t: EditingTemplate) -> dict[str, Any]:
        try:
            effects_raw = json.loads(getattr(t, "effects_json", "{}") or "{}")
        except Exception:
            effects_raw = {}
        effects_cfg = EffectsConfig.from_dict(effects_raw)
        return {
            "id": t.id,
            "name": t.name,
            "description": t.description,
            "preset_category": getattr(t, "preset_category", "podcast"),
            "aspect_ratio": t.aspect_ratio,
            "target_width": t.target_width,
            "target_height": t.target_height,
            "framing_mode": t.framing_mode,
            "smoothing_alpha": t.smoothing_alpha,
            "punch_in_zoom": getattr(t, "punch_in_zoom", True),
            "split_screen_enabled": getattr(t, "split_screen_enabled", True),
            "remove_silence": t.remove_silence,
            "min_silence_ms": t.min_silence_ms,
            "silence_threshold_db": t.silence_threshold_db,
            "silence_pad_ms": t.silence_pad_ms,
            "subtitle_enabled": t.subtitle_enabled,
            "subtitle_style": t.subtitle_style,
            "subtitle_font_size": t.subtitle_font_size,
            "subtitle_primary_color": t.subtitle_primary_color,
            "subtitle_highlight_color": t.subtitle_highlight_color,
            "subtitle_position_y_pct": t.subtitle_position_y_pct,
            "max_words_per_line": t.max_words_per_line,
            "font_family": getattr(t, "font_family", "Inter"),
            "secondary_font_family": getattr(t, "secondary_font_family", "Playfair Display"),
            "font_weight": int(getattr(t, "font_weight", 600) or 600),
            "letter_spacing": float(getattr(t, "letter_spacing", 0.0) or 0.0),
            "line_spacing": float(getattr(t, "line_spacing", 1.22) or 1.22),
            "subtitle_animation": getattr(t, "subtitle_animation", "fade_rise"),
            "caption_auto_contrast": bool(getattr(t, "caption_auto_contrast", True)),
            "effects": effects_cfg.to_dict(),
            "hook_style_default": getattr(t, "hook_style_default", "animated_headline"),
            "hook_duration_default_sec": float(getattr(t, "hook_duration_default_sec", 2.5) or 2.5),
            "show_disclosure_overlay": t.show_disclosure_overlay,
            "disclosure_position": t.disclosure_position,
            "brand_badge_text": t.brand_badge_text,
            "loudnorm_enabled": t.loudnorm_enabled,
            "is_default": t.is_default,
            "created_at": t.created_at.isoformat(),
        }

    def create_template(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = dict(data)
        if "effects" in payload and payload["effects"] is not None:
            eff = payload.pop("effects")
            payload["effects_json"] = json.dumps(EffectsConfig.from_dict(eff).to_dict())
        elif "effects" in payload:
            payload.pop("effects")
        with self.db.session() as session:
            if payload.get("is_default"):
                for other in session.scalars(select(EditingTemplate)).all():
                    other.is_default = False
            tpl = EditingTemplate(**{k: v for k, v in payload.items() if hasattr(EditingTemplate, k)})
            session.add(tpl)
            session.flush()
            session.refresh(tpl)
            return self.serialize_template(tpl)

    def update_template(self, template_id: int, updates: dict[str, Any]) -> dict[str, Any]:
        payload = dict(updates)
        if "effects" in payload and payload["effects"] is not None:
            eff = payload.pop("effects")
            payload["effects_json"] = json.dumps(EffectsConfig.from_dict(eff).to_dict())
        elif "effects" in payload:
            payload.pop("effects")
        with self.db.session() as session:
            tpl = session.get(EditingTemplate, template_id)
            if not tpl:
                raise KeyError(f"Template {template_id} not found.")
            if payload.get("is_default"):
                for other in session.scalars(select(EditingTemplate)).all():
                    other.is_default = False
            for k, v in payload.items():
                if v is not None and hasattr(tpl, k):
                    setattr(tpl, k, v)
            session.flush()
            session.refresh(tpl)
            return self.serialize_template(tpl)

    def delete_template(self, template_id: int) -> None:
        with self.db.session() as session:
            tpl = session.get(EditingTemplate, template_id)
            if not tpl:
                raise KeyError(f"Template {template_id} not found.")
            session.delete(tpl)

    def create_clip_from_moment(
        self,
        *,
        source_id: int,
        transaction=None,
        moment_id: int | None = None,
        campaign_id: int | None = None,
        template_id: int | None = None,
        title: str | None = None,
        trim_start_sec: float | None = None,
        trim_end_sec: float | None = None,
        platform_target: str | None = None,
        render_quality: str = "final",
        broll_path: str | None = None,
        broll_start_sec: float | None = None,
        broll_end_sec: float | None = None,
        social_account_label: str = "primary_account",
        hook_text: str | None = None,
        hook_style: str | None = None,
        hook_duration_sec: float | None = None,
        crop_mode: str | None = None,
        style_overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with (nullcontext(transaction) if transaction is not None else self.db.session()) as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            moment = session.get(MomentCandidate, moment_id) if moment_id else None
            if moment_id is not None and moment is None:
                raise KeyError(f"Moment {moment_id} not found.")
            if moment and moment.source_id != source_id:
                raise ValueError("Moment does not belong to specified source.")

            if template_id:
                tpl = session.get(EditingTemplate, template_id)
                if tpl is None:
                    raise KeyError(f"Template {template_id} not found.")
            else:
                tpl = session.scalar(select(EditingTemplate).where(EditingTemplate.is_default.is_(True)))
                if not tpl:
                    tpl = session.scalar(select(EditingTemplate).order_by(EditingTemplate.id.asc()))

            eff_campaign_id = campaign_id or (moment.campaign_id if moment else None)
            campaign = session.get(Campaign, eff_campaign_id) if eff_campaign_id else None

            if eff_campaign_id and campaign is None:
                raise KeyError(f"Campaign {eff_campaign_id} not found.")
            start_sec = float(trim_start_sec if trim_start_sec is not None else (moment.start_sec if moment else 0.0))
            end_sec = float(
                trim_end_sec
                if trim_end_sec is not None
                else (moment.end_sec if moment else min(src.duration_sec or 30.0, 45.0))
            )
            if start_sec < 0 or end_sec > src.duration_sec + 0.001:
                raise ValueError("Trim must lie inside the source duration.")
            if end_sec <= start_sec:
                raise ValueError("trim_end_sec must be greater than trim_start_sec.")

            hashtags = json.loads(campaign.required_hashtags_json or "[]") if campaign else []
            clip_title = (title or (moment.suggested_title if moment else f"Clip from {src.title}"))[:255]
            desc_base = (getattr(moment, "suggested_description", "") or moment.hook_line) if moment else src.title
            if hashtags:
                desc_base = f"{desc_base}\n\n{' '.join(hashtags)}"

            eff_platform_target = platform_target or (
                campaign.platform if (campaign and campaign.platform in PLATFORM_SAFE_ZONES) else "universal_vertical"
            )
            eff_quality = "draft" if render_quality == "draft" else "final"
            eff_hook_style = hook_style or (getattr(tpl, "hook_style_default", "animated_headline") if tpl else "animated_headline")
            eff_hook_dur = (
                float(hook_duration_sec)
                if hook_duration_sec is not None
                else float(getattr(tpl, "hook_duration_default_sec", 2.5) if tpl else 2.5)
            )
            eff_hook_text = (hook_text if hook_text is not None else "").strip()
            if not eff_hook_text and moment is not None and eff_hook_style != "none":
                eff_hook_text = " ".join((moment.hook_line or "").strip().split()[:6])

            eff_crop_mode = (
                crop_mode
                or (style_overrides.get("crop_mode") if isinstance(style_overrides, dict) else None)
                or (tpl.framing_mode if tpl else "auto_active_speaker")
            )
            clip = Clip(
                source_id=source_id,
                campaign_id=eff_campaign_id,
                moment_id=moment_id,
                template_id=tpl.id if tpl else None,
                title=clip_title,
                description=desc_base,
                hashtags_json=json.dumps(hashtags),
                trim_start_sec=round(start_sec, 3),
                trim_end_sec=round(end_sec, 3),
                crop_mode=eff_crop_mode,
                remove_silence=tpl.remove_silence if tpl else True,
                platform_target=eff_platform_target,
                render_quality=eff_quality,
                broll_path=broll_path,
                broll_start_sec=broll_start_sec,
                broll_end_sec=broll_end_sec,
                social_account_label=social_account_label or "primary_account",
                disclosure_text_override=(campaign.disclosure_text if (campaign and campaign.disclosure_required) else None),
                hook_text=eff_hook_text or None,
                hook_style=eff_hook_style,
                hook_duration_sec=max(0.0, min(8.0, eff_hook_dur)),
                style_overrides_json=json.dumps({**(style_overrides or {}),
                                                 "_history": {"source_gap_clock": _SOURCE_GAP_CLOCK}}),
            )
            if moment:
                moment.status = "selected"
            session.add(clip)
            session.flush()
            session.refresh(clip)
            return self.serialize_clip(clip)

    @staticmethod
    def serialize_clip(c: Clip) -> dict[str, Any]:
        try:
            style_ov = json.loads(getattr(c, "style_overrides_json", "") or "null")
        except Exception:
            style_ov = None
        history_meta: dict[str, Any] = {}
        if isinstance(style_ov, dict):
            style_ov = dict(style_ov)
            raw_hist = style_ov.pop("_history", None)
            if isinstance(raw_hist, dict):
                history_meta = raw_hist
        return {
            "id": c.id,
            "source_id": c.source_id,
            "campaign_id": c.campaign_id,
            "moment_id": c.moment_id,
            "template_id": c.template_id,
            "title": c.title,
            "description": c.description,
            "hashtags": json.loads(c.hashtags_json or "[]"),
            "trim_start_sec": c.trim_start_sec,
            "trim_end_sec": c.trim_end_sec,
            "crop_mode": c.crop_mode,
            "crop_x_bias": c.crop_x_bias,
            "remove_silence": c.remove_silence,
            "disclosure_text_override": c.disclosure_text_override,
            "captions_override": json.loads(c.captions_override_json) if c.captions_override_json else None,
            "hook_text": getattr(c, "hook_text", None),
            "hook_style": getattr(c, "hook_style", "animated_headline"),
            "hook_duration_sec": float(getattr(c, "hook_duration_sec", 2.5) or 0.0),
            "style_overrides": style_ov or None,
            "can_undo": bool(history_meta.get("undo")),
            "can_redo": bool(history_meta.get("redo")),
            "undo_count": len(history_meta.get("undo") or []),
            "redo_count": len(history_meta.get("redo") or []),
            "creator_minutes_spent": c.creator_minutes_spent,
            "platform_target": getattr(c, "platform_target", "universal_vertical"),
            "compliance_attestations": json.loads(getattr(c, "compliance_attestations_json", "{}") or "{}"),
            "render_status": c.render_status,
            "render_quality": getattr(c, "render_quality", "final"),
            "output_video_path": c.output_video_path,
            "thumbnail_path": c.thumbnail_path,
            "broll_path": getattr(c, "broll_path", None),
            "broll_start_sec": getattr(c, "broll_start_sec", None),
            "broll_end_sec": getattr(c, "broll_end_sec", None),
            "rendered_duration_sec": c.rendered_duration_sec,
            "rendered_width": c.rendered_width,
            "rendered_height": c.rendered_height,
            "encoder_used": c.encoder_used,
            "render_error": c.render_error,
            "processing_time_sec": getattr(c, "processing_time_sec", 0.0),
            "social_account_label": getattr(c, "social_account_label", "primary_account"),
            "rejection_reason": getattr(c, "rejection_reason", None),
            "compliance_status": c.compliance_status,
            "compliance_results": json.loads(c.compliance_results_json or "[]"),
            "review_status": c.review_status,
            "approved_by": c.approved_by,
            "approved_at": c.approved_at.isoformat() if c.approved_at else None,
            "review_notes": c.review_notes,
            "expected_payout_snapshot_usd": c.expected_payout_snapshot_usd,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
        }

    def _resolve_clip_visual_config(
        self,
        tpl: EditingTemplate | None,
        clip: Clip,
        campaign: Campaign | None,
        *,
        override_dict: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve effective typography, effects, hook, and campaign guardrails cleanly."""
        from clipflow.services.director import EditingDirector

        style_ov: dict[str, Any] = {}
        raw_ov = getattr(clip, "style_overrides_json", None)
        if raw_ov:
            try:
                parsed = json.loads(raw_ov)
                if isinstance(parsed, dict):
                    style_ov.update(parsed)
            except Exception:
                pass
        # Preview overrides cannot silently replace the source clock of a saved cut.
        saved_history = style_ov.get("_history")
        source_time_gaps = isinstance(saved_history, dict) and saved_history.get("source_gap_clock") == _SOURCE_GAP_CLOCK
        if isinstance(override_dict, dict):
            style_ov.update({k: v for k, v in override_dict.items() if v is not None})
        style_ov.pop("_history", None)

        sub_style = str(style_ov.get("subtitle_style") or (tpl.subtitle_style if tpl else "modern_podcast"))
        font_family = str(style_ov.get("font_family") or (getattr(tpl, "font_family", "Inter") if tpl else "Inter"))
        sec_font = str(
            style_ov.get("secondary_font_family")
            or (getattr(tpl, "secondary_font_family", "Playfair Display") if tpl else "Playfair Display")
        )
        font_weight = int(style_ov.get("font_weight") or (getattr(tpl, "font_weight", 600) if tpl else 600))
        letter_spacing = float(
            style_ov["letter_spacing"]
            if "letter_spacing" in style_ov
            else (getattr(tpl, "letter_spacing", 0.0) if tpl else 0.0)
        )
        line_spacing = float(
            style_ov.get("line_spacing")
            or (getattr(tpl, "line_spacing", 1.22) if tpl else 1.22)
        )
        sub_anim = str(
            style_ov.get("subtitle_animation")
            or (getattr(tpl, "subtitle_animation", "fade_rise") if tpl else "fade_rise")
        )
        auto_contrast = bool(
            style_ov["caption_auto_contrast"]
            if "caption_auto_contrast" in style_ov
            else (getattr(tpl, "caption_auto_contrast", True) if tpl else True)
        )
        raw_fs = style_ov.get("subtitle_font_size")
        sub_font_size = int(
            raw_fs
            or (tpl.subtitle_font_size if tpl else 56)
        )
        if not raw_fs and sub_style in {"studio_podcast", "cinematic_editorial", "emotional_storytelling", "luxury_editorial", "documentary", "kinetic_typography"}:
            sub_font_size = max(sub_font_size, 70)
        sub_primary = str(
            style_ov.get("subtitle_primary_color")
            or (tpl.subtitle_primary_color if tpl else "#F8FAFC")
        )
        sub_highlight = str(
            style_ov.get("subtitle_highlight_color")
            or (tpl.subtitle_highlight_color if tpl else "#EAB308")
        )
        sub_y_pct = float(
            style_ov["subtitle_position_y_pct"]
            if "subtitle_position_y_pct" in style_ov
            else (tpl.subtitle_position_y_pct if tpl else 0.74)
        )
        max_words = int(
            style_ov.get("max_words_per_line")
            or (tpl.max_words_per_line if tpl else 4)
        )

        # Merge Effects: template effects_json -> clip effects_json / nested effects dict -> direct keys
        _grade_aliases = {
            "documentary_warm": "kodak_warm",
            "editorial_contrast": "clean_commercial",
        }

        def _norm_eff(d: dict[str, Any] | None) -> dict[str, Any]:
            if not isinstance(d, dict):
                return {}
            out = dict(d)
            if isinstance(out.get("color_grade_preset"), str):
                g_key = out["color_grade_preset"].lower().strip()
                if g_key in _grade_aliases:
                    out["color_grade_preset"] = _grade_aliases[g_key]
            return out

        tpl_eff_raw: dict[str, Any] = {}
        if tpl and getattr(tpl, "effects_json", None):
            try:
                tpl_eff_raw = json.loads(tpl.effects_json or "{}")
            except Exception:
                tpl_eff_raw = {}
        eff_cfg = EffectsConfig.from_dict(_norm_eff(tpl_eff_raw))
        if isinstance(style_ov.get("effects"), dict):
            eff_cfg = eff_cfg.merged_with(_norm_eff(style_ov["effects"]))
        eff_cfg = eff_cfg.merged_with(_norm_eff(style_ov))

        tpl_punch_zoom = (
            bool(style_ov["punch_in_zoom"])
            if "punch_in_zoom" in style_ov
            else (bool(getattr(tpl, "punch_in_zoom", True)) if tpl else True)
        )
        overlay_allowed = not bool(campaign and not campaign.overlay_logo_allowed)
        has_broll = bool(getattr(clip, "broll_path", None))

        director = EditingDirector()
        eff_cfg, broll_ok, overlay_ok, punch_zoom_ok, comp_overrides = director.apply_campaign_guardrails(
            campaign,
            eff_cfg,
            allow_broll=has_broll,
            overlay_allowed=overlay_allowed,
            punch_in_zoom=tpl_punch_zoom,
        )
        sound_raw = style_ov.get("sound_design") or style_ov.get("sound") or {}
        sound_cfg, snd_overrides = director.apply_sound_guardrails(
            campaign,
            SoundDesignConfig.from_dict(sound_raw),
            preserve_original_edit=eff_cfg.preserve_original_edit,
        )
        comp_overrides.extend(snd_overrides)

        hook_text = (getattr(clip, "hook_text", None) or "").strip()
        hook_style = str(
            getattr(clip, "hook_style", None)
            or (getattr(tpl, "hook_style_default", "animated_headline") if tpl else "animated_headline")
        )
        hook_dur = float(
            getattr(clip, "hook_duration_sec", None)
            if getattr(clip, "hook_duration_sec", None) is not None
            else (getattr(tpl, "hook_duration_default_sec", 2.5) if tpl else 2.5)
        )
        if not overlay_ok:
            hook_style = "none"

        wide_portrait = style_ov.get("wide_portrait")
        reframing = None
        if wide_portrait is not None and not eff_cfg.preserve_original_edit:
            reframing = WidePortrait.model_validate(wide_portrait)
        return {
            "source_time_gaps": source_time_gaps,
            "wide_portrait": reframing,
            "graphics_renderer": style_ov.get("graphics_renderer", "editorial"),
            "tracked_screen_reveal_enabled": style_ov.get("tracked_screen_reveal_enabled") is True,
            "subtitle_style": sub_style,
            "caption_mode": str(style_ov.get("caption_mode") or "auto"),
            "font_family": font_family,
            "secondary_font_family": sec_font,
            "font_weight": font_weight,
            "letter_spacing": letter_spacing,
            "line_spacing": line_spacing,
            "subtitle_animation": sub_anim,
            "caption_auto_contrast": auto_contrast,
            "subtitle_font_size": sub_font_size,
            "subtitle_primary_color": sub_primary,
            "subtitle_highlight_color": sub_highlight,
            "subtitle_position_y_pct": sub_y_pct,
            "has_explicit_sub_y": "subtitle_position_y_pct" in style_ov,
            "max_words_per_line": max_words,
            "effects": eff_cfg,
            "sound": sound_cfg,
            "allow_broll": broll_ok,
            "overlay_allowed": overlay_ok,
            "punch_in_zoom": punch_zoom_ok,
            "hook_text": hook_text,
            "hook_style": hook_style,
            "hook_duration_sec": max(0.0, hook_dur),
            "behind_subject_text": str(style_ov.get("behind_subject_text") or "").strip(),
            "behind_subject_duration_sec": max(0.0, min(8.0, float(style_ov.get("behind_subject_duration_sec") or 3.6))),
            "behind_subject_depth_enabled": bool(
                style_ov.get("behind_subject_depth_enabled", bool(style_ov.get("behind_subject_text")))
            ),
            "wide_framing_mode": str(style_ov.get("wide_framing_mode") or "auto"),
            "transition_style": str(style_ov.get("transition_style") or "cut"),
            "stage_header_enabled": bool(
                style_ov.get("stage_header_enabled", style_ov.get("wide_framing_mode") == "editorial_stage")
            ),
            "analytical_ledger_enabled": bool(
                style_ov.get(
                    "analytical_ledger_enabled",
                    style_ov.get("wide_framing_mode") == "editorial_stage"
                    or sub_style in {"cinematic_editorial", "vox_editorial", "documentary"},
                )
            ),
            "numeric_counter_enabled": bool(style_ov.get("numeric_counter_enabled", False)),
            "numeric_counter_mode": str(
                style_ov.get("numeric_counter_mode")
                or ("counter" if sub_style == "kinetic_typography" else "minimal")
            ),
            "source_attribution": str(style_ov.get("source_attribution") or "").strip(),
            "vox_callouts_enabled": bool(
                style_ov.get("vox_callouts_enabled", sub_style in {"vox_editorial", "studio_podcast"})
            ),
            "campaign_overrides": comp_overrides,
        }

    @staticmethod
    def _graphics_type(vis):
        return {
            key: vis[key]
            for key in (
                "subtitle_style",
                "caption_mode",
                "hook_style",
                "font_family",
                "secondary_font_family",
                "font_weight",
                "letter_spacing",
                "line_spacing",
                "subtitle_animation",
                "caption_auto_contrast",
                "subtitle_font_size",
                "subtitle_primary_color",
                "subtitle_highlight_color",
            )
        }

    def graphics_timeline(self, clip_id: int) -> GraphicsTimeline:
        """Resolve source-clock keeps and output-clock captions without decoding video or running ASR."""
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            tpl = session.get(EditingTemplate, clip.template_id) if clip.template_id else None
            if not tpl:
                tpl = session.scalar(select(EditingTemplate).where(EditingTemplate.is_default.is_(True)))
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            vis = self._resolve_clip_visual_config(tpl, clip, campaign)
            segments = session.scalars(select(TranscriptSegment).where(
                TranscriptSegment.source_id == src.id, TranscriptSegment.end_sec >= clip.trim_start_sec,
                TranscriptSegment.start_sec <= clip.trim_end_sec).order_by(TranscriptSegment.segment_index))
            words = [w for seg in segments for w in json.loads(seg.words_json or "[]")]
            keeps, remapped = compute_keep_segments(
                words, Path(src.audio_wav_path) if src.audio_wav_path else None,
                clip.trim_start_sec, clip.trim_end_sec,
                remove_silence=bool(clip.remove_silence) and not vis["effects"].preserve_original_edit,
                source_time_gaps=vis["source_time_gaps"],
                min_silence_ms=tpl.min_silence_ms if tpl else 750,
                silence_threshold_db=tpl.silence_threshold_db if tpl else -38,
                pad_ms=tpl.silence_pad_ms if tpl else 160)
            if clip.captions_override_json:
                remapped = json.loads(clip.captions_override_json)
            if remapped:
                remapped = repair_word_timings(remapped, min_duration_sec=0.12, max_end_sec=keeps[-1].out_end)
            return GraphicsTimeline(
                **self._graphics_type(vis),
                source_ranges=[(k.src_start, k.src_end) for k in keeps],
                plate_duration_sec=keeps[-1].out_end,
                captions_override=[{key: w[key] for key in ("word", "start", "end")} for w in remapped
                                   if w["end"] > w["start"]] if not tpl or tpl.subtitle_enabled else [],
                hook_text=vis["hook_text"] if vis["hook_style"] != "none" else "",
                hook_duration_sec=vis["hook_duration_sec"],
                subtitle_position_y_pct=vis["subtitle_position_y_pct"],
                wide_framing_mode=vis["wide_framing_mode"] if vis["wide_framing_mode"] in {"auto", "dual_stack", "editorial_stage", "kinetic_rack"} else "auto",
                transition_style=vis["transition_style"] if vis["transition_style"] in {"cut", "mask_wipe"} else "cut",
            )

    def render_clip(
        self,
        clip_id: int,
        *,
        quality: str = "final",
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        eff_quality = "draft" if quality == "draft" else "final"
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if clip is None:
                raise KeyError(f"Clip {clip_id} not found.")
            self.guard_distribution_edit(session, clip_id)
            if clip.render_status == "rendering":
                raise ValueError("A render is already in progress for this clip.")
            clip.render_status = "rendering"
            clip.render_quality = eff_quality
            clip.render_error = None
            clip.review_status = "pending_review"
            clip.approved_at = clip.approved_by = None
        try:
            with ExitStack() as resources:
                return self._render(clip_id, eff_quality, progress_cb, resources)
        except Exception as exc:
            with self.db.session() as session:
                clip = session.get(Clip, clip_id)
                if clip:
                    clip.render_status = "failed"
                    clip.render_error = str(exc)[:800]
            raise

    def _render(self, clip_id: int, quality: str, progress_cb, resources: ExitStack):
        import time as _time
        _t_render_start = _time.perf_counter()
        child_env = render_environment(resources.enter_context(TemporaryDirectory(prefix="clipflow-media-")))
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            if not src:
                raise KeyError(f"Source {clip.source_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            tpl = session.get(EditingTemplate, clip.template_id) if clip.template_id else None
            if not tpl:
                tpl = session.scalar(select(EditingTemplate).where(EditingTemplate.is_default.is_(True)))
            segments = session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.source_id == src.id, TranscriptSegment.end_sec >= clip.trim_start_sec, TranscriptSegment.start_sec <= clip.trim_end_sec)
                .order_by(TranscriptSegment.segment_index.asc())
            ).all()


            video_path = verify_source_file(src)
            wav_path = Path(src.audio_wav_path) if src.audio_wav_path else None
            scene_cache = Path(src.scene_cache_path) if src.scene_cache_path else None
            has_audio = src.has_audio
            src_fps = float(src.fps or 30.0)
            src_dur = float(src.duration_sec or 0.0)

            trim_start = max(0.0, float(clip.trim_start_sec))
            trim_end = min(src_dur, float(clip.trim_end_sec)) if src_dur > 0 else float(clip.trim_end_sec)
            if trim_end <= trim_start:
                trim_end = trim_start + 1.0

            crop_mode = clip.crop_mode
            crop_x_bias = float(clip.crop_x_bias or 0.0)
            remove_silence = bool(clip.remove_silence)
            captions_override = json.loads(clip.captions_override_json) if clip.captions_override_json else None

            # Effective template & quality settings
            base_w = tpl.target_width if tpl else 1080
            base_h = tpl.target_height if tpl else 1920
            eff_quality = "draft" if quality == "draft" else "final"
            scale_factor = 0.5 if eff_quality == "draft" else 1.0
            target_w = max(2, (int(round(base_w * scale_factor)) // 2) * 2)
            target_h = max(2, (int(round(base_h * scale_factor)) // 2) * 2)
            smoothing_alpha = tpl.smoothing_alpha if tpl else 0.14
            tpl_split_enabled = bool(getattr(tpl, "split_screen_enabled", True)) if tpl else True
            min_silence_ms = tpl.min_silence_ms if tpl else 750
            silence_thresh_db = tpl.silence_threshold_db if tpl else -38.0
            silence_pad_ms = tpl.silence_pad_ms if tpl else 160
            sub_enabled = tpl.subtitle_enabled if tpl else True
            show_disclosure = tpl.show_disclosure_overlay if tpl else True
            disclosure_pos = tpl.disclosure_position if tpl else "top_left"
            loudnorm_enabled = tpl.loudnorm_enabled if tpl else True

            vis = self._resolve_clip_visual_config(tpl, clip, campaign)
            sub_style = vis["subtitle_style"]
            sub_font_size = vis["subtitle_font_size"]
            sub_primary = vis["subtitle_primary_color"]
            sub_highlight = vis["subtitle_highlight_color"]
            sub_y_pct = vis["subtitle_position_y_pct"]
            max_words_line = vis["max_words_per_line"]
            tpl_punch_zoom = bool(vis["punch_in_zoom"])
            effects_cfg: EffectsConfig = vis["effects"]
            if effects_cfg.preserve_original_edit:
                remove_silence = False
            sound_cfg: SoundDesignConfig = vis["sound"]
            hook_text = vis["hook_text"]
            hook_style = vis["hook_style"]
            hook_duration_sec = vis["hook_duration_sec"]
            brand_badge = tpl.brand_badge_text if (tpl and vis["overlay_allowed"]) else None

            emphasis_terms: set[str] = set()
            if campaign is not None:
                for kw_src in (campaign.brand_name, campaign.title):
                    emphasis_terms.update(re.findall(r"[a-z0-9]{4,}", (kw_src or "").lower()))
                for tag in json.loads(campaign.required_hashtags_json or "[]"):
                    emphasis_terms.add(str(tag).lstrip("#").lower())

            broll_path_str = getattr(clip, "broll_path", None) if vis["allow_broll"] else None
            broll_start = float(getattr(clip, "broll_start_sec", None) or 0.0)
            broll_end = float(getattr(clip, "broll_end_sec", None) or 0.0)
            broll_file: Path | None = None
            if broll_path_str:
                broll_file = Path(broll_path_str).expanduser().resolve()
                if not broll_file.exists() or not broll_file.is_file():
                    raise ValueError(f"Licensed B-roll file not found: {broll_file}")
                broll_src_row = session.scalar(
                    select(SourceMedia).where(
                        (SourceMedia.managed_path == str(broll_file)) | (SourceMedia.original_path == str(broll_file))
                    )
                )
                if broll_src_row is not None and not broll_src_row.permission_verified:
                    raise ValueError("Configured B-roll asset must have verified usage permissions.")
            if campaign and campaign.platform in PLATFORM_SAFE_ZONES:
                platform_target = campaign.platform
            else:
                platform_target = getattr(clip, "platform_target", "universal_vertical")
            safe_zone = get_platform_safe_zone(platform_target)

            disclosure_text = clip.disclosure_text_override
            if disclosure_text is None and campaign and campaign.disclosure_required:
                disclosure_text = campaign.disclosure_text
            if not show_disclosure and not (campaign and campaign.disclosure_required):
                disclosure_text = None

        caps = detect_hardware(self.settings.hardware_profile)
        ffmpeg = caps.ffmpeg_path
        if not ffmpeg:
            raise RuntimeError("ffmpeg binary is required for rendering clips.")

        if progress_cb:
            progress_cb(10.0, "computing_silence_and_captions")

        raw_words: list[dict[str, Any]] = []
        for s in segments:
            raw_words.extend(json.loads(s.words_json or "[]"))

        keep_segments, remapped_words = compute_keep_segments(
            raw_words,
            wav_path,
            trim_start,
            trim_end,
            remove_silence=remove_silence,
            source_time_gaps=vis["source_time_gaps"],
            min_silence_ms=min_silence_ms,
            silence_threshold_db=silence_thresh_db,
            pad_ms=silence_pad_ms,
        )
        words_for_captions = captions_override if captions_override is not None else remapped_words
        out_duration = keep_segments[-1].out_end

        scene_cuts: list[float] = []
        if scene_cache and scene_cache.exists():
            try:
                scene_cuts = [float(x) for x in json.loads(scene_cache.read_text(encoding="utf-8"))]
            except Exception:
                scene_cuts = []
        cut_out_times = _map_src_cuts_to_out_times(scene_cuts, keep_segments)
        segment_cut_times = [round(ks.out_start, 4) for ks in keep_segments[1:]]

        if progress_cb:
            progress_cb(25.0, "tracking_active_speaker_mediapipe")

        framing_res = analyze_active_speaker_centers(
            video_path,
            keep_segments,
            scene_cuts,
            self.settings.models_dir,
            wav_path=wav_path,
            crop_mode=crop_mode,
            crop_x_bias=crop_x_bias,
            smoothing_alpha=smoothing_alpha,
            sample_fps=caps.cv_sample_fps,
            analysis_width=caps.cv_analysis_width,
            include_framing=True,
        )
        if isinstance(framing_res, dict):
            framing = framing_res
        else:
            framing = {
                "cx_samples": framing_res[0],
                "left_samples": framing_res[0],
                "right_samples": framing_res[0],
                "dual_speaker_ratio": 0.0,
                "dt": framing_res[1],
            }
        cx_samples = framing["cx_samples"]
        left_samples = framing["left_samples"]
        right_samples = framing["right_samples"]
        cx_dt = float(framing["dt"])
        framing_cut_times = _framing_cut_times(scene_cuts, keep_segments, cut_out_times, cx_dt)
        letterbox_bounds = framing.get("letterbox_bounds")

        if progress_cb:
            progress_cb(45.0, "preparing_audio_and_overlays")

        self.settings.renders_dir.mkdir(parents=True, exist_ok=True)
        self.settings.thumbnails_dir.mkdir(parents=True, exist_ok=True)
        out_name = f"clip_{clip_id}_draft.mp4" if eff_quality == "draft" else f"clip_{clip_id}.mp4"
        out_mp4 = self.settings.renders_dir / out_name
        tmp_mp4 = resources.enter_context(staged_file(self.settings.renders_dir, ".mp4"))
        tmp_audio = resources.enter_context(staged_file(self.settings.renders_dir, ".wav"))
        thumb_path = self.settings.thumbnails_dir / f"clip_{clip_id}.jpg"

        # Compute meaningful transition & reaction beats upfront for both film burns and synchronized SFX
        beat_times: list[float] = []
        if effects_cfg.film_burn_intensity > 0.0 or (
            sound_cfg.sound_design_enabled and sound_cfg.film_burn_sfx and not sound_cfg.structural_sfx_only
        ):
            if hook_text and hook_duration_sec > 0.4:
                beat_times.append(round(hook_duration_sec, 3))
            beat_times.extend(cut_out_times[:6])
            if wav_path is not None and wav_path.exists():
                from clipflow.services.moments import compute_wav_energy_bins
                e_bins = compute_wav_energy_bins(wav_path, bin_sec=0.5)
                if e_bins:
                    b0 = max(0, int(trim_start / 0.5))
                    b1 = min(len(e_bins), max(b0 + 1, int(trim_end / 0.5)))
                    local_bins = e_bins[b0:b1]
                    if local_bins:
                        peak_i = int(np.argmax(local_bins))
                        beat_times.append(round(min(max(0.2, out_duration - 0.3), peak_i * 0.5), 3))

        if has_audio:
            inputs = "".join(f"[in{i}]" for i in range(len(keep_segments)))
            audio_filters = [
                f"[0:a:0]aresample=48000:async=1:first_pts=0,apad,asplit={len(keep_segments)}{inputs}"
            ]
            concat_inputs: list[str] = []
            for idx, ks in enumerate(keep_segments):
                seg_dur = max(0.01, ks.src_end - ks.src_start)
                fade_chain = ""
                if seg_dur > 0.06:
                    fade_d = 0.012
                    if idx > 0 or len(keep_segments) == 1:
                        fade_chain += f",afade=t=in:st=0:d={fade_d:.3f}"
                    if idx < len(keep_segments) - 1 or seg_dur >= 0.25:
                        fade_chain += f",afade=t=out:st={max(0.0, seg_dur - fade_d):.4f}:d={fade_d:.3f}"
                audio_filters.append(
                    f"[in{idx}]atrim=start={ks.src_start-trim_start:.4f}:end={ks.src_end-trim_start:.4f},asetpts=PTS-STARTPTS{fade_chain}[a{idx}]"
                )
                concat_inputs.append(f"[a{idx}]")
            if len(concat_inputs) > 1:
                audio_filters.append(f"{''.join(concat_inputs)}concat=n={len(concat_inputs)}:v=0:a=1[ac]")
                dlg_src = "[ac]"
            else:
                dlg_src = "[a0]"

            # Dialogue polish (optional gentle noise reduction + vocal clarity EQ)
            dlg_fx: list[str] = []
            if sound_cfg.denoise_enabled and eff_quality == "final":
                dlg_fx.append("afftdn=nf=-25")
            if sound_cfg.dialogue_enhance:
                dlg_fx.append("highpass=f=85,equalizer=f=3200:t=q:w=1.2:g=1.8")
            dlg_filter = ",".join(dlg_fx) if dlg_fx else "anull"
            audio_filters.append(
                f"{dlg_src}aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,{dlg_filter},asplit=2[dlg][key]"
            )

            extra_audio_inputs: list[str] = []
            next_in_idx = 1
            mix_labels: list[str] = ["[dlg]"]

            # Optional licensed music bed with sidechain vocal ducking
            music_file: Path | None = None
            if sound_cfg.background_music_path:
                cand_music = Path(sound_cfg.background_music_path).expanduser().resolve()
                if cand_music.exists() and cand_music.is_file():
                    music_file = cand_music
            if music_file is not None and out_duration > 0.5:
                extra_audio_inputs.extend(["-stream_loop", "-1", "-i", str(music_file)])
                m_idx = next_in_idx
                next_in_idx += 1
                fade_d = min(0.8, out_duration * 0.25)
                fade_st = max(0.0, out_duration - fade_d)
                audio_filters.append(
                    f"[{m_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                    f"atrim=0:{out_duration:.4f},asetpts=PTS-STARTPTS,volume={sound_cfg.music_gain_db:.1f}dB[mraw]"
                )
                if sound_cfg.music_duck_db > 0.5:
                    ratio = min(16.0, max(1.5, 1.0 + sound_cfg.music_duck_db / 3.0))
                    audio_filters.append(
                        f"[mraw][key]sidechaincompress=threshold=0.018:ratio={ratio:.1f}:attack=15:release=350:makeup=1[mduck]"
                    )
                    mus_lbl = "[mduck]"
                else:
                    audio_filters.append("[key]anullsink")
                    mus_lbl = "[mraw]"
                audio_filters.append(f"{mus_lbl}afade=t=out:st={fade_st:.4f}:d={fade_d:.3f}[mus]")
                mix_labels.append("[mus]")
            else:
                audio_filters.append("[key]anullsink")

            # Optional ambient analog warmth bed (windowed with 300ms fade ramps or continuous)
            sfx_cache = self.settings.audio_cache_dir / "sfx"
            if sound_cfg.sound_design_enabled and out_duration > 0.8 and (
                sound_cfg.ambient_bed_windows or sound_cfg.ambient_bed_intensity > 0.02
            ):
                amb_wav = ensure_sfx_wav("ambient_warm", sfx_cache)
                extra_audio_inputs.extend(["-stream_loop", "-1", "-i", str(amb_wav)])
                a_idx = next_in_idx
                next_in_idx += 1
                if sound_cfg.ambient_bed_windows:
                    base_amp = 10.0 ** (-26.0 / 20.0)
                    win_terms = [
                        f"between(t,{ws:.3f},{we:.3f})*min(1,max(0,(t-{ws:.3f})/0.30))*min(1,max(0,({we:.3f}-t)/0.30))"
                        for ws, we in sound_cfg.ambient_bed_windows
                        if we > ws and ws < out_duration
                    ]
                    if win_terms:
                        win_expr = "+".join(win_terms)
                        audio_filters.append(
                            f"[{a_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                            f"atrim=0:{out_duration:.4f},asetpts=PTS-STARTPTS,"
                            f"volume='{base_amp:.5f}*min(1,{win_expr})':eval=frame[amb]"
                        )
                    else:
                        audio_filters.append(
                            f"[{a_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                            f"atrim=0:{out_duration:.4f},asetpts=PTS-STARTPTS,volume=0.0[amb]"
                        )
                else:
                    amb_db = -34.0 + sound_cfg.ambient_bed_intensity * 12.0
                    audio_filters.append(
                        f"[{a_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"atrim=0:{out_duration:.4f},asetpts=PTS-STARTPTS,volume={amb_db:.1f}dB[amb]"
                    )
                mix_labels.append("[amb]")

            # Synchronized beat SFX cues (swoosh on hook, film burns on burn beats, whoosh on cuts)
            sfx_events = plan_sfx_events(
                duration_sec=out_duration,
                cut_times=cut_out_times + segment_cut_times,
                beat_times=beat_times,
                has_hook=bool(hook_text and hook_style != "none" and hook_duration_sec > 0.2),
                cfg=sound_cfg,
            )
            for s_i, ev in enumerate(sfx_events):
                sfx_wav = ensure_sfx_wav(ev["name"], sfx_cache)
                extra_audio_inputs.extend(["-i", str(sfx_wav)])
                s_idx = next_in_idx
                next_in_idx += 1
                delay_ms = max(0, int(round(float(ev["t"]) * 1000)))
                audio_filters.append(
                    f"[{s_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                    f"adelay={delay_ms}:all=1,volume={float(ev['gain_db']):.1f}dB[sx{s_i}]"
                )
                mix_labels.append(f"[sx{s_i}]")

            if len(mix_labels) > 1:
                audio_filters.append(
                    f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0:duration=first,atrim=0:{out_duration:.4f}[amixed]"
                )
                last_label = "[amixed]"
            else:
                last_label = "[dlg]"

            tail_fade = (
                f",afade=t=out:st={max(0.0, out_duration - 0.015):.4f}:d=0.015"
                if out_duration >= 0.25
                else ""
            )
            if loudnorm_enabled and out_duration >= 2.5:
                # Two-pass measured linear loudnorm keeps heterogeneous clips at -14 LUFS instead of dynamic single-pass drift
                ln_filter = f"{last_label}loudnorm=I=-14:TP=-1.5:LRA=11"
                meas_filters = [*audio_filters, f"{ln_filter}:print_format=json[ameas]"]
                meas_cmd = [
                    ffmpeg, "-v", "info", "-y", "-ss", f"{trim_start:.4f}",
                    "-t", f"{trim_end-trim_start:.4f}", "-i", str(video_path),
                    *extra_audio_inputs,
                    "-filter_complex", ";".join(meas_filters),
                    "-map", "[ameas]", "-vn", "-f", "null", "-",
                ]
                ln_params = ""
                try:
                    mproc = subprocess.run(meas_cmd, env=child_env, capture_output=True, text=True, timeout=180)
                    stderr_txt = getattr(mproc, "stderr", None) or ""
                    if mproc.returncode == 0 and stderr_txt:
                        j_start = stderr_txt.rfind("{")
                        j_end = stderr_txt.rfind("}")
                        if 0 <= j_start < j_end:
                            stats = json.loads(stderr_txt[j_start : j_end + 1])
                            vals = [
                                float(stats.get(k))
                                for k in ("input_i", "input_lra", "input_tp", "input_thresh", "target_offset")
                            ]
                            if all(np.isfinite(v) for v in vals) and vals[0] > -65.0:
                                ln_params = (
                                    f":measured_I={vals[0]:.2f}:measured_LRA={vals[1]:.2f}"
                                    f":measured_TP={vals[2]:.2f}:measured_thresh={vals[3]:.2f}"
                                    f":offset={vals[4]:.2f}:linear=true"
                                )
                except (_SubprocessError, OSError, json.JSONDecodeError, ValueError, TypeError):
                    ln_params = ""
                audio_filters.append(
                    f"{ln_filter}{ln_params}{tail_fade},alimiter=limit=0.84:attack=5:release=50:level=false:latency=true[aout]"
                )
            else:
                audio_filters.append(f"{last_label}anull{tail_fade},alimiter=limit=0.89:attack=5:release=50:level=false:latency=true[aout]")

            audio_cmd = [
                ffmpeg, "-v", "error", "-y", "-ss", f"{trim_start:.4f}",
                "-t", f"{trim_end-trim_start:.4f}", "-i", str(video_path),
                *extra_audio_inputs,
                "-filter_complex", ";".join(audio_filters),
                "-map", "[aout]",
                "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
                str(tmp_audio),
            ]
            aproc = subprocess.run(audio_cmd, env=child_env, capture_output=True, text=True, timeout=300)
            if aproc.returncode != 0:
                raise RuntimeError(f"FFmpeg audio trim/norm failed: {aproc.stderr[-600:]}")

        # Probe source dimensions and color characteristics for HDR-to-SDR + BT.709 handling
        probe = probe_media(video_path, caps.ffprobe_path)
        dec_h = min(probe.height, target_h) if eff_quality == "draft" else (min(probe.height, target_h) if probe.height > target_h else probe.height)
        if dec_h <= 0:
            dec_h = 480 if eff_quality == "draft" else 720
        dec_w = int(round((probe.width * (dec_h / max(1, probe.height))) / 2.0)) * 2
        if dec_w <= 0:
            dec_w = 854 if eff_quality == "draft" else 1280

        use_gaming_split = (
            crop_mode == "gaming_facecam_top"
            or (crop_mode == "auto_layout" and framing.get("facecam_box") is not None and dec_w > dec_h)
            or (
                crop_mode in {"auto_active_speaker", "single_speaker"}
                and bool(framing.get("pip_confirmed"))
                and dec_w > dec_h
            )
        )
        pip_rect = framing.get("pip_rect")
        pip_screen_mode = str(framing.get("pip_screen_mode") or "fill_center")
        use_split_screen = (not use_gaming_split) and (crop_mode == "split_screen")
        podcast_plan: dict[str, Any] | None = None
        podcast_shots: list[PodcastShot] = []
        if (
            not use_gaming_split
            and not use_split_screen
            and dec_w >= dec_h
            and (
                crop_mode == "auto_podcast_director"
                or (crop_mode in {"auto_layout", "auto_active_speaker"} and framing["dual_speaker_ratio"] >= 0.30)
            )
        ):
            podcast_plan = plan_podcast_camera_shots(
                video_path,
                keep_segments,
                words_for_captions,
                framing,
                crop_mode=crop_mode,
                out_duration=out_duration,
                wide_framing_mode=vis["wide_framing_mode"],
            )
            podcast_plan["source_cuts"] = sorted(set(cut_out_times + segment_cut_times))
            podcast_plan["letterbox_bounds"] = letterbox_bounds
            lock_camera_composition(podcast_plan, podcast_plan["source_cuts"], out_duration)
            podcast_shots = podcast_plan["shots"]
        gaming_facecam_box = framing.get("facecam_box")

        out_fps = min(24.0 if eff_quality == "draft" else 30.0, max(15.0, src_fps))
        span_dur = trim_end - trim_start

        effects_proc = EffectsProcessor(
            target_w,
            target_h,
            out_fps,
            out_duration,
            effects_cfg,
            beat_times=beat_times,
        )

        if words_for_captions:
            words_for_captions = repair_word_timings(
                words_for_captions,
                min_duration_sec=0.12,
                max_end_sec=out_duration,
            )

        is_single_word = (
            vis["caption_mode"] == "single_word"
            or max_words_line == 1
            or (vis["caption_mode"] == "auto" and sub_style in SINGLE_WORD_STYLES)
        )

        # Prepare subtitle overlay cache strictly inside scaled platform safe zones
        chunks = (
            _group_word_chunks(
                words_for_captions,
                max_words=max_words_line,
                style=sub_style,
                caption_mode=vis["caption_mode"],
            )
            if sub_enabled
            else []
        )
        vox_events: list[VoxCalloutEvent] = []
        offer = None
        if vis["vox_callouts_enabled"] and vis["overlay_allowed"] and not effects_cfg.preserve_original_edit:
            vox_events = plan_vox_callouts(
                words_for_captions,
                out_duration,
                hook_duration_sec=hook_duration_sec if hook_text else 0.0,
            )
            if vis["stage_header_enabled"] or vis["numeric_counter_enabled"]:
                vox_events = [e for e in vox_events if e.kind == "folder_diagram"]
        if sub_style == "studio_podcast":
            offer = plan_offer_support(words_for_captions,out_duration) if vis["vox_callouts_enabled"] and vis["overlay_allowed"] and not effects_cfg.preserve_original_edit else None
            if offer:
                # Return to the interview on the next source camera cut when it is very close.
                nearby_cut = next((t for t in cut_out_times if offer.end_sec < t <= offer.end_sec+.35), None)
                if nearby_cut is not None:
                    offer = replace(offer, end_sec=nearby_cut)
            vox_events = [offer] if offer else [e for e in vox_events if e.kind == "folder_diagram"]
        vox_cache: dict[tuple[int, int], Overlay | None] = {}
        sub_strip_h = max(72, int(round(128 * scale_factor))) if is_single_word else max(110, int(round(320 * scale_factor)))
        scaled_sz = _scale_safe_zone(safe_zone, scale_factor)
        min_sub_top = scaled_sz.top_px + int(round(120 * scale_factor))
        max_safe_sub_y0 = max(min_sub_top, target_h - scaled_sz.bottom_px - sub_strip_h)
        if use_gaming_split:
            if pip_screen_mode == "fit_screen":
                sub_y0 = max(min_sub_top, min(max_safe_sub_y0, int(target_h * 0.745) - sub_strip_h // 2))
            else:
                # Keep captions clean over the gameplay lower split or near split seam without colliding HUD
                sub_y0 = max(min_sub_top, min(max_safe_sub_y0, int(target_h * max(sub_y_pct, 0.72)) - sub_strip_h // 2))
        else:
            eff_sub_y_pct = sub_y_pct
            if not use_split_screen and not vis.get("has_explicit_sub_y") and sub_enabled and video_path.exists():
                try:
                    t_samples = [
                        trim_start + max(0.05, span_dur * frac)
                        for frac in (0.18, 0.5, 0.82)
                    ]
                    raw_boxes = list(sample_faces(video_path, t_samples))
                    portrait_boxes = [b for b in raw_boxes if b[0] <= 0.78 and b[2] >= 0.22]
                    if portrait_boxes:
                        eff_sub_y_pct = max(0.40, min(0.80, float(caption_position(sub_y_pct, portrait_boxes))))
                except Exception:
                    eff_sub_y_pct = sub_y_pct
            sub_y0 = max(min_sub_top, min(max_safe_sub_y0, int(target_h * eff_sub_y_pct) - sub_strip_h // 2))

        lanes = {}
        clean_single_styles = {
            "studio_podcast",
            "modern_podcast",
            "cinematic_editorial",
            "emotional_storytelling",
            "luxury_editorial",
            "documentary",
            "kinetic_typography",
            "minimalist",
        }
        if sub_style in clean_single_styles and podcast_plan and not vis.get("has_explicit_sub_y"):
            lanes = caption_lanes(
                video_path,
                podcast_plan,
                keep_segments,
                wide_framing_mode=vis["wide_framing_mode"],
            )
            for group in chunks:
                shot = next((shot for shot in podcast_shots if shot.out_start <= group["start"] < shot.out_end), None)
                if shot in lanes:
                    group["anchor_y"] = lanes[shot]

        if offer:
            for group in chunks:
                if offer.start_sec <= group["start"] < offer.end_sec:
                    group["anchor_y"] = CAPTION_LANE

        banner = podcast_plan["banner"] if podcast_plan else None
        protected_bottom = 0
        if banner and banner.get("detected"):
            usable = int(dec_h * max(0.5, float(banner["banner_top_pct"]) - 0.015))
            protected_bottom = round((dec_h - usable) * target_w / max(1, dec_w))

        # The flag is experimental and opt-in. No overlays on protected,
        # preserved, or multi-pane modes until their paint geometry is available.
        screen_reveal = None
        if (
            vis.get("tracked_screen_reveal_enabled") and vis["overlay_allowed"]
            and not effects_cfg.preserve_original_edit and campaign is None
            and not protected_bottom and broll_file is None
            and vis["wide_portrait"] is None and vis["wide_framing_mode"] == "auto"
            and not use_gaming_split and not use_split_screen
        ):
            screen_reveal = ScreenReveal(target_w, target_h, out_fps, PixelBox(
                scaled_sz.left_px, scaled_sz.top_px,
                target_w-scaled_sz.right_px, target_h-scaled_sz.bottom_px,
            ))
        initial_caption_y = sub_y0

        editorial_plan: GraphicsTimeline | None = None
        if podcast_shots or is_single_word or words_for_captions or screen_reveal is not None:
            eff_wide_mode = (
                vis["wide_framing_mode"]
                if vis["wide_framing_mode"] in {"auto", "dual_stack", "editorial_stage", "kinetic_rack"}
                else "auto"
            )
            eff_trans_style = (
                vis["transition_style"]
                if vis["transition_style"] in {"cut", "mask_wipe"}
                else "cut"
            )
            if chunks:
                cap_words_tl = [
                    {k: w[k] for k in ("word", "start", "end")}
                    for c in chunks
                    for w in c["words"]
                    if float(w["end"]) > float(w["start"]) and str(w.get("word", "")).strip()
                ]
            else:
                cap_words_tl = [
                    {k: w[k] for k in ("word", "start", "end")}
                    for w in (words_for_captions or [])
                    if float(w["end"]) > float(w["start"]) and str(w.get("word", "")).strip()
                ]
            if cap_words_tl:
                cap_words_tl = repair_word_timings(cap_words_tl, min_duration_sec=0.05, max_end_sec=out_duration)
                cap_words_tl = [
                    {k: w[k] for k in ("word", "start", "end")}
                    for w in cap_words_tl
                    if float(w["end"]) > float(w["start"])
                ][:4000]
            eff_sub_y_tl = max(0.2, min(0.9, (sub_y0 + sub_strip_h / 2) / max(1, target_h)))
            eff_hook_dur_tl = max(0.0, min(8.0, float(hook_duration_sec)))
            eff_hook_text_tl = (hook_text[:120] if hook_style != "none" else "")
            base_tl = GraphicsTimeline(
                **self._graphics_type(vis),
                source_ranges=[(s.src_start, s.src_end) for s in keep_segments],
                plate_duration_sec=out_duration,
                captions_override=cap_words_tl,
                hook_text=eff_hook_text_tl,
                hook_duration_sec=eff_hook_dur_tl,
                subtitle_position_y_pct=eff_sub_y_tl,
                wide_framing_mode=eff_wide_mode,
                transition_style=eff_trans_style,
            )
            face_obs_flat = (
                (
                    [
                        f
                        for _, _, group in (podcast_plan.get("speaker_samples") or [])
                        for f in group
                        if isinstance(f, (tuple, list)) and len(f) >= 3
                    ]
                    or podcast_plan.get("face_centers")
                )
                if podcast_plan
                else None
            )
            events = plan_editorial_events(
                base_tl,
                wide_framing_mode=vis["wide_framing_mode"],
                shots=podcast_shots,
                face_obs=face_obs_flat,
                camera_events=podcast_plan.get("camera_events") if podcast_plan else None,
            )
            for graphic in vox_events:
                g_start = round(max(0.0, float(graphic.start_sec)), 3)
                g_end = round(min(out_duration, float(graphic.end_sec)), 3)
                if g_end <= g_start + 0.01:
                    continue
                is_dup = any(
                    ev.kind == "diagram"
                    and (
                        abs(ev.start - g_start) < 0.5
                        or not (ev.end <= g_start or ev.start >= g_end)
                    )
                    for ev in events
                )
                if not is_dup:
                    events.append(
                        EditorialEvent(
                            kind="diagram",
                            start=g_start,
                            end=g_end,
                            decision=graphic.kind,
                            reason="The graphic illustrates a relationship or quantity from the transcript.",
                            payload={
                                "headline": graphic.headline,
                                "sublabel": graphic.sublabel,
                                "vox_kind": graphic.kind,
                            },
                        )
                    )
            events.append(
                EditorialEvent(
                    kind="color",
                    start=0.0,
                    end=round(out_duration, 3),
                    decision=effects_cfg.color_grade_preset or "none",
                    reason="Color treatment resolved from editable template and campaign rules.",
                )
            )
            valid_events: list[EditorialEvent] = []
            for ev in events:
                s_clamped = max(0.0, float(ev.start))
                e_clamped = min(out_duration, float(ev.end))
                if e_clamped > s_clamped + 0.005:
                    if s_clamped != ev.start or e_clamped != ev.end:
                        ev = ev.model_copy(update={"start": round(s_clamped, 3), "end": round(e_clamped, 3)})
                    valid_events.append(ev)
            editorial_plan = GraphicsTimeline(
                **{k: v for k, v in base_tl.model_dump().items() if k != "editorial_events"},
                editorial_events=valid_events,
            )
            if podcast_plan is not None:
                podcast_plan["editorial_plan"] = editorial_plan

        def _render_behind_title_rgba(text: str) -> np.ndarray:
            from clipflow.core.typography import load_editorial_font, measure_tracked_text, draw_tracked_text
            b_img = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
            b_draw = ImageDraw.Draw(b_img)
            b_label = text.upper()
            b_lines = b_label.split(" ", 1) if (len(b_label) > 7 and " " in b_label) else [b_label]
            b_size = max(44, int(round((102 if len(b_lines) == 2 else 128) * scale_factor)))
            b_font = load_editorial_font("Bebas Neue", b_size, weight=800)
            while b_size > int(40 * scale_factor):
                max_bw = max(measure_tracked_text(b_draw, ln, b_font, letter_spacing=3.5 * scale_factor)[0] for ln in b_lines)
                if max_bw <= int(target_w * 0.90):
                    break
                b_size = int(b_size * 0.88)
                b_font = load_editorial_font("Bebas Neue", b_size, weight=800)
            by_cur = max(scaled_sz.top_px + int(round(12 * scale_factor)), int(round(target_h * 0.082)))
            for ln in b_lines:
                btw, bth = measure_tracked_text(b_draw, ln, b_font, letter_spacing=3.5 * scale_factor)
                bx = (target_w - btw) // 2
                draw_tracked_text(
                    b_draw,
                    (bx + int(round(4 * scale_factor)), by_cur + int(round(6 * scale_factor))),
                    ln,
                    b_font,
                    (10, 12, 16, 145),
                    letter_spacing=3.5 * scale_factor,
                )
                draw_tracked_text(
                    b_draw,
                    (bx, by_cur),
                    ln,
                    b_font,
                    (244, 232, 204, 240),
                    letter_spacing=3.5 * scale_factor,
                )
                by_cur += int(round(bth * 0.96))
            return np.array(b_img, dtype=np.uint8)

        behind_title_rgba: np.ndarray | None = None
        behind_start = 0.05
        behind_end = float(vis.get("behind_subject_duration_sec") or 0.0)
        behind_text = str(vis.get("behind_subject_text") or "").strip()
        if vis["overlay_allowed"] and not effects_cfg.preserve_original_edit:
            if behind_text and behind_end > 0.1:
                behind_title_rgba = _render_behind_title_rgba(behind_text)
            elif vis.get("behind_subject_depth_enabled") and editorial_plan is not None:
                depth_ev = next(
                    (ev for ev in editorial_plan.editorial_events if ev.kind == "depth_title"),
                    None,
                )
                if depth_ev is not None:
                    ev_text = str((depth_ev.payload or {}).get("text") or depth_ev.decision).strip()
                    if ev_text:
                        behind_title_rgba = _render_behind_title_rgba(ev_text)
                        behind_start = float(depth_ev.start)
                        behind_end = float(depth_ev.end)

        top_overlay = _render_top_overlay_strip(
            target_w,
            disclosure_text,
            brand_badge,
            disclosure_pos,
            safe_zone=safe_zone,
            scale_factor=scale_factor,
        )
        attr_overlay = (
            _render_source_attribution_overlay(
                target_w,
                vis["source_attribution"],
                safe_zone=safe_zone,
                scale_factor=scale_factor,
            )
            if (
                vis["overlay_allowed"]
                and not effects_cfg.preserve_original_edit
                and vis.get("source_attribution")
                and not brand_badge
            )
            else None
        )
        motion_overlay_cache: OrderedDict[tuple[str, int, int], Overlay | None] = OrderedDict()

        def _get_motion_overlay(
            layer_kind: str,
            ev_idx: int,
            ev: EditorialEvent,
            t_out_val: float,
        ) -> Overlay | None:
            q_tick = round(t_out_val * 24)
            key = (layer_kind, ev_idx, q_tick)
            if key in motion_overlay_cache:
                motion_overlay_cache.move_to_end(key)
                return motion_overlay_cache[key]
            q_t = q_tick / 24.0
            if q_t < ev.start:
                q_t = ev.start
            elif q_t >= ev.end:
                q_t = max(ev.start, ev.end - 1e-4)
            safe_r = max(scaled_sz.left_px + int(round(120 * scale_factor)), target_w - scaled_sz.right_px)
            rgba = None
            if layer_kind == "stage_header":
                rgba = render_editorial_stage_header(
                    ev,
                    q_t,
                    target_w,
                    target_h,
                    safe_left=scaled_sz.left_px,
                    safe_right=safe_r,
                    safe_top=scaled_sz.top_px + round(12 * scale_factor),
                    scale_factor=scale_factor,
                )
            elif layer_kind == "ledger":
                rgba = render_analytical_ledger(
                    ev,
                    q_t,
                    target_w,
                    target_h,
                    safe_left=scaled_sz.left_px,
                    safe_right=safe_r,
                    protected_bottom=protected_bottom,
                    scale_factor=scale_factor,
                )
            elif layer_kind == "numeric_counter":
                rgba = render_numeric_counter_strip(
                    ev,
                    q_t,
                    target_w,
                    target_h,
                    variant=vis["numeric_counter_mode"],
                    safe_left=scaled_sz.left_px,
                    safe_right=safe_r,
                    safe_bottom=scaled_sz.bottom_px,
                    protected_bottom=protected_bottom,
                    scale_factor=scale_factor,
                )
            ov = _prepare_cached_overlay(rgba) if rgba is not None else None
            motion_overlay_cache[key] = ov
            if len(motion_overlay_cache) > 24:
                motion_overlay_cache.popitem(last=False)
            return ov
        sub_cache: dict[tuple[Any, ...], Overlay] = {}
        hook_cache: dict[int, Overlay | None] = {}
        caption_cursor = 0
        last_bg_luma = 60.0

        hook_y_pct = (
            (0.328 if pip_screen_mode == "fit_screen" else 0.355)
            if use_gaming_split
            else (0.48 if (podcast_shots and vis["wide_framing_mode"] in {"auto", "dual_stack"}) else 0.125)
        )

        def _get_hook_overlay(t_out: float) -> Overlay | None:
            if not hook_text or hook_style == "none" or hook_duration_sec <= 0.1 or t_out > hook_duration_sec:
                return None
            step_key = round(t_out, 6) if sub_style == "studio_podcast" else int(round(t_out * 15.0))
            if step_key not in hook_cache:
                if len(hook_cache) > 8:
                    hook_cache.clear()
                if sub_style == "studio_podcast":
                    rgba = editorial_headline(hook_text, t_out, hook_duration_sec, target_w, target_h,
                                              scaled_sz.left_px, target_w-scaled_sz.right_px,
                                              target_h-scaled_sz.bottom_px)
                    hook_cache[step_key] = _prepare_cached_overlay(rgba) if rgba is not None else None
                    return hook_cache[step_key]
                rgba = render_hook_overlay(
                    target_w,
                    target_h,
                    hook_text,
                    hook_style,
                    t_out=t_out,
                    hook_duration_sec=hook_duration_sec,
                    safe_left=scaled_sz.left_px,
                    safe_right=max(scaled_sz.left_px + 200, target_w - scaled_sz.right_px),
                    safe_top=scaled_sz.top_px + int(round(44 * scale_factor)),
                    scale_factor=scale_factor,
                    font_family=vis["font_family"],
                    secondary_font_family=vis["secondary_font_family"],
                    primary_color=sub_primary,
                    accent_color=sub_highlight,
                    y_anchor_pct=hook_y_pct if hook_y_pct > 0.15 else None,
                )
                hook_cache[step_key] = _prepare_cached_overlay(rgba) if rgba is not None else None
            return hook_cache[step_key]

        def _get_subtitle_overlay(t_out: float, bg_luma: float) -> Overlay | None:
            nonlocal caption_cursor
            while caption_cursor < len(chunks) and t_out >= chunks[caption_cursor]["end"] + (0 if chunks[caption_cursor].get("single") else .12):
                caption_cursor += 1
            if caption_cursor < len(chunks):
                c_idx = caption_cursor
                ch = chunks[c_idx]
                if ch["start"] - (0 if ch.get("single") else .08) <= t_out:
                    w_idx = 0
                    for wi, w in enumerate(ch["words"]):
                        if t_out >= w["start"] - 0.04:
                            w_idx = wi
                    attack = min(.105, (ch["end"]-ch["start"])*.45) if sub_style == "studio_podcast" else .20
                    raw_prog = max(0.0, min(1.0, (t_out - ch["start"]) / attack))
                    # Quantize onset animation into 6 cached steps + dark/bright luma bucket
                    prog_q = round(raw_prog * 5.0) / 5.0
                    luma_bucket = 2 if bg_luma >= 158.0 else (1 if bg_luma > 138.0 else 0)
                    key = (c_idx, w_idx, prog_q, luma_bucket)
                    if key not in sub_cache:
                        sub_cache.clear()
                        sub_cache[key] = _render_subtitle_strip(
                            target_w,
                            sub_strip_h,
                            ch["words"],
                            w_idx,
                            sub_style,
                            sub_font_size,
                            sub_primary,
                            sub_highlight,
                            safe_zone=safe_zone,
                            scale_factor=scale_factor,
                            emphasis_terms=emphasis_terms,
                            font_family=vis["font_family"],
                            secondary_font_family=vis["secondary_font_family"],
                            font_weight=vis["font_weight"],
                            letter_spacing=vis["letter_spacing"],
                            line_spacing=vis["line_spacing"],
                            subtitle_animation=vis["subtitle_animation"],
                            anim_progress=prog_q,
                            bg_luminance=bg_luma,
                            auto_contrast=vis["caption_auto_contrast"],
                        )
                    return sub_cache[key]
            return None

        if progress_cb:
            progress_cb(60.0, f"rendering_video_{caps.video_encoder}")

        if probe.is_hdr:
            src_prim = probe.color_primaries or "bt2020"
            vf_decode = (
                f"fps={out_fps:.3f},scale={dec_w}:{dec_h},"
                f"format=gbrpf32le,tonemap=hable:desat=0,"
                f"setparams=color_trc=linear:color_primaries={src_prim},"
                f"colorspace=all=bt709:range=tv,format=bgr24"
            )
        else:
            vf_decode = (
                f"fps={out_fps:.3f},"
                f"scale={dec_w}:{dec_h}:in_color_matrix=auto:out_color_matrix=bt709:out_range=tv,"
                f"format=bgr24"
            )

        decode_cmd = [
            ffmpeg,
            "-ss", f"{trim_start:.4f}",
            "-i", str(video_path),
            "-t", f"{span_dur:.4f}",
            "-vf", vf_decode,
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "pipe:1",
        ]

        enc_args = build_ffmpeg_encoder_args(caps.video_encoder, quality_preset=eff_quality)
        encode_cmd = [
            ffmpeg, "-y",
            "-f", "rawvideo",
            "-pix_fmt", "bgr24",
            "-s", f"{target_w}x{target_h}",
            "-r", f"{out_fps:.3f}",
            "-i", "pipe:0",
        ]
        total_expected_out_frames = max(1, int(round(out_duration * out_fps)))
        browser_layer = None
        graphics_warning = None
        if offer and vis["graphics_renderer"] == "browser":
            graphics_warning = "The offer insert uses native compositing to place live footage and contrast-aware captions."
        if not offer and vis["graphics_renderer"] == "browser" and (chunks or (hook_text and hook_style != "none")):
            try:
                layer = resources.enter_context(staged_file(self.settings.renders_dir, ".mov"))
                timeline = GraphicsTimeline(
                    **self._graphics_type(vis),
                    captions_override=[], hook_text=hook_text if hook_style != "none" and sub_style != "studio_podcast" else "",
                    hook_duration_sec=hook_duration_sec, hook_position_y_pct=hook_y_pct, subtitle_position_y_pct=(sub_y0+sub_strip_h/2)/target_h,
                )
                alpha_movie(layer, ffmpeg, timeline, chunks, target_w, target_h, out_fps, total_expected_out_frames)
                browser_layer = layer
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                graphics_warning = f"Browser graphics unavailable; used editorial captions. {exc}"
                logger.warning("%s", graphics_warning)

        if browser_layer:
            encode_cmd.extend(["-i", str(browser_layer)])
        has_output_audio = has_audio and tmp_audio.exists()
        if has_output_audio:
            encode_cmd.extend(["-i", str(tmp_audio)])
        color_filter = ("scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                        "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv")
        if browser_layer:
            encode_cmd.extend(["-filter_complex", f"[0:v][1:v]overlay=repeatlast=0,{color_filter}[v]", "-map", "[v]"])
        else:
            encode_cmd.extend(["-vf", color_filter, "-map", "0:v:0"])
        if has_output_audio:
            encode_cmd.extend(["-map", f"{2 if browser_layer else 1}:a:0", "-c:a", "aac", "-b:a", "192k", "-shortest"])
        else:
            encode_cmd.append("-an")
        encode_cmd.extend(
            [
                *enc_args,
                "-movflags", "+faststart",
                str(tmp_mp4),
            ]
        )

        def start_process(cmd, **pipes):
            diagnostics = resources.enter_context(TemporaryFile())
            proc = subprocess.Popen([cmd[0], "-v", "error", "-nostats", *cmd[1:]], stderr=diagnostics, env=child_env, **pipes)

            def close_process():
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                for stream in (proc.stdout, proc.stdin):
                    if stream is not None:
                        try:
                            stream.close()
                        except BrokenPipeError:
                            pass
            resources.callback(close_process)
            return proc, diagnostics

        dec_proc, dec_log = start_process(decode_cmd, stdout=subprocess.PIPE)
        enc_proc, enc_log = start_process(encode_cmd, stdin=subprocess.PIPE)

        broll_proc = None
        broll_frame_bytes = target_w * target_h * 3
        has_broll = bool(broll_file and broll_end > broll_start and broll_start < out_duration and broll_end > 0.0)
        if has_broll and broll_file is not None:
            broll_cmd = [
                ffmpeg,
                "-stream_loop", "-1",
                "-i", str(broll_file),
                "-vf", (
                    f"fps={out_fps:.3f},"
                    f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase:in_color_matrix=auto:out_color_matrix=bt709,"
                    f"crop={target_w}:{target_h},format=bgr24"
                ),
                "-f", "rawvideo",
                "-pix_fmt", "bgr24",
                "pipe:1",
            ]
            broll_proc, _ = start_process(broll_cmd, stdout=subprocess.PIPE)

        frame_bytes = dec_w * dec_h * 3
        crop_h = dec_h
        crop_w = min(dec_w, max(2, int(round((crop_h * target_w / target_h) / 2.0)) * 2))
        slate_haar_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        slate_haar = cv2.CascadeClassifier(str(slate_haar_xml)) if slate_haar_xml.exists() else None

        keep_index = 0
        reveal_previous_keep = 0
        reveal_cut_frames = {round(t*out_fps) for t in cut_out_times} if screen_reveal is not None else set()
        src_frame_idx = 0
        out_frame_idx = 0
        behind_state: dict[str, Any] = {}
        prev_shot_ref: PodcastShot | None = None
        prev_canvas: np.ndarray | None = None
        prev_src_tiny: np.ndarray | None = None
        has_mask_wipe = bool(
            editorial_plan
            and any(ev.kind == "transition" and ev.decision == "mask_wipe" for ev in editorial_plan.editorial_events)
        )

        try:
            assert dec_proc.stdout is not None
            assert enc_proc.stdin is not None
            while True:
                raw = dec_proc.stdout.read(frame_bytes)
                if len(raw) < frame_bytes:
                    break
                src_t = trim_start + (src_frame_idx / out_fps)
                src_frame_idx += 1

                # Select the nearest source frame for each output-clock tick.
                t_out = out_frame_idx / out_fps
                while keep_index < len(keep_segments) and t_out >= keep_segments[keep_index].out_end:
                    keep_index += 1
                if keep_index == len(keep_segments):
                    continue
                segment = keep_segments[keep_index]
                wanted = segment.src_start + t_out - segment.out_start
                if src_t + 0.5 / out_fps < wanted:
                    continue

                frame = np.frombuffer(raw, dtype=np.uint8).reshape((dec_h, dec_w, 3))
                manual_pair = vis["wide_portrait"]
                pair_active = manual_pair is not None and manual_pair.includes(wanted)
                active_shot: PodcastShot | None = None
                eff_shot: PodcastShot | None = None
                # A manually approved reframe keeps the source camera and its real interaction.
                # Managed campaign banners take precedence over the custom layout.
                if pair_active and not (podcast_plan and podcast_plan["banner"]["detected"]):
                    canvas = manual_pair.compose(frame,target_w,target_h)
                elif use_gaming_split:
                    gx = interpolate_crop_center(cx_samples, cx_dt, t_out, framing_cut_times)
                    canvas = _compose_gaming_split_frame(
                        frame,
                        gaming_facecam_box,
                        gx,
                        target_w,
                        target_h,
                        pip_rect=pip_rect,
                        screen_mode=pip_screen_mode,
                        letterbox_bounds=letterbox_bounds,
                    )
                elif use_split_screen:
                    lx = interpolate_crop_center(left_samples, cx_dt, t_out, framing_cut_times)
                    rx = interpolate_crop_center(right_samples, cx_dt, t_out, framing_cut_times)
                    canvas = _compose_dual_split_frame(
                        frame,
                        lx,
                        rx,
                        target_w,
                        target_h,
                        letterbox_bounds=letterbox_bounds,
                    )
                elif podcast_shots:
                    active_shot = podcast_shots[-1]
                    for sh_cand in podcast_shots:
                        if sh_cand.out_start <= t_out <= sh_cand.out_end:
                            active_shot = sh_cand
                            break
                    eff_shot = active_shot
                    if active_shot.shot_type != "wide_twoshot":
                        live_now = _live_faces_at(podcast_plan, t_out)
                        if live_now is not None and len(live_now) >= 2 and (live_now[-1][0] - live_now[0][0]) >= 0.20:
                            dom_face = max(live_now, key=lambda f: float(f[3]) * 2.0 + float(f[2]))
                            eff_shot = replace(active_shot, shot_type="wide_twoshot", cx=float(dom_face[0]))
                    canvas = compose_podcast(
                        frame,
                        podcast_plan,
                        eff_shot,
                        target_w,
                        target_h,
                        t_out=t_out,
                        wide_framing_mode=vis["wide_framing_mode"],
                    )
                    if eff_shot is not active_shot and not vis.get("has_explicit_sub_y"):
                        if vis["wide_framing_mode"] == "editorial_stage":
                            sub_y0 = max(min_sub_top, min(max_safe_sub_y0, round(target_h * 0.740) - sub_strip_h // 2))
                        elif vis["wide_framing_mode"] in {"auto", "dual_stack"}:
                            sub_y0 = max(min_sub_top, min(max_safe_sub_y0, round(target_h * 0.50) - sub_strip_h // 2))
                    elif active_shot in lanes:
                        sub_y0 = max(min_sub_top, min(max_safe_sub_y0, round(target_h * lanes[active_shot]) - sub_strip_h // 2))
                else:
                    cur_src_tiny = cv2.resize(frame, (120, 68), interpolation=cv2.INTER_AREA)
                    eff_t_out = t_out
                    if prev_src_tiny is not None:
                        near_cut = next((ct for ct in framing_cut_times if t_out < ct <= t_out + 0.065), None)
                        if near_cut is not None:
                            cut_jump = float(np.mean(np.abs(cur_src_tiny.astype(np.int16) - prev_src_tiny.astype(np.int16))))
                            if cut_jump >= 16.0:
                                eff_t_out = near_cut + 0.001
                    prev_src_tiny = cur_src_tiny

                    face_samples = framing.get("face_present_samples")
                    has_face_now = False
                    if face_samples:
                        f_idx = min(len(face_samples) - 1, max(0, int(round(eff_t_out / max(1e-4, cx_dt)))))
                        has_face_now = bool(face_samples[f_idx])
                    sp_samples = framing.get("speaker_samples")
                    has_large_live_face = False
                    if sp_samples:
                        sp_idx = min(len(sp_samples) - 1, max(0, int(round(eff_t_out / max(1e-4, cx_dt)))))
                        sp_faces = sp_samples[sp_idx][2]
                        has_large_live_face = bool(sp_faces and max(float(f[2]) for f in sp_faces) >= 0.26)
                    pillarbox_span = (
                        detect_pillarboxed_insert_bounds(frame, letterbox_bounds=letterbox_bounds)
                        if (dec_w > dec_h and crop_mode not in {"left", "right", "custom"} and not has_large_live_face)
                        else None
                    )
                    if pillarbox_span is not None:
                        canvas = compose_pillarbox_fit_frame(
                            frame,
                            pillarbox_span[0],
                            pillarbox_span[1],
                            target_w,
                            target_h,
                            letterbox_bounds=letterbox_bounds,
                        )
                    elif (
                        dec_w > dec_h
                        and crop_mode not in {"left", "right", "custom"}
                        and not has_face_now
                        and is_wide_graphic_slate(frame, letterbox_bounds=letterbox_bounds)
                        and not _frame_has_face_guard(frame, slate_haar)
                    ):
                        canvas = compose_wide_fit_frame(
                            frame,
                            target_w,
                            target_h,
                            letterbox_bounds=letterbox_bounds,
                            backdrop_gain=0.12,
                        )
                    else:
                        cx = interpolate_crop_center(
                            cx_samples,
                            cx_dt,
                            eff_t_out,
                            framing_cut_times,
                            shot_centers=framing.get("short_shot_centers"),
                        )
                        zoom = compute_punch_zoom_factor(
                            eff_t_out,
                            cut_out_times,
                            segment_cut_times,
                            enabled=(tpl_punch_zoom and crop_mode not in {"center", "custom"} and dec_w >= dec_h),
                        )
                        canvas = self._crop_vertical_frame(
                            frame,
                            cx,
                            target_w,
                            target_h,
                            dec_w,
                            dec_h,
                            crop_w,
                            crop_h,
                            zoom=zoom,
                            letterbox_bounds=letterbox_bounds,
                        )

                cut_reset = active_shot is not prev_shot_ref
                if cut_reset:
                    behind_state.pop("prev_alpha", None)
                prev_shot_ref = active_shot

                if has_broll and broll_proc is not None and broll_proc.stdout is not None and broll_start <= t_out <= broll_end:
                    braw = broll_proc.stdout.read(broll_frame_bytes)
                    if len(braw) == broll_frame_bytes:
                        bframe = np.frombuffer(braw, dtype=np.uint8).reshape((target_h, target_w, 3))
                        fade = min(1.0, (t_out - broll_start) / 0.25, (broll_end - t_out) / 0.25)
                        fade = max(0.0, fade)
                        if fade >= 0.99:
                            canvas[:] = bframe
                        elif fade > 0.01:
                            cv2.addWeighted(bframe, fade, canvas, 1.0 - fade, 0.0, dst=canvas)

                if has_mask_wipe and editorial_plan is not None:
                    active_wipe = next(
                        (
                            ev
                            for ev in editorial_plan.editorial_events
                            if ev.kind == "transition" and ev.decision == "mask_wipe" and ev.start <= t_out < ev.end
                        ),
                        None,
                    )
                    if active_wipe is not None and prev_canvas is not None:
                        canvas = apply_mask_wipe(prev_canvas, canvas, active_wipe, t_out=t_out)
                    else:
                        prev_canvas = canvas.copy()

                if behind_title_rgba is not None and behind_start <= t_out <= behind_end:
                    b_fade = max(0.0, min(1.0, (t_out - behind_start) / 0.25, (behind_end - t_out) / 0.28))
                    if b_fade > 0.02:
                        step_title = behind_title_rgba if b_fade >= 0.99 else np.stack(
                            [behind_title_rgba[:, :, 0], behind_title_rgba[:, :, 1], behind_title_rgba[:, :, 2],
                             np.clip(behind_title_rgba[:, :, 3].astype(np.float32) * b_fade, 0, 255).astype(np.uint8)],
                            axis=-1,
                        )
                        face_box = _resolve_behind_face_box(podcast_plan, active_shot, t_out, vis["wide_framing_mode"])
                        canvas = apply_behind_subject_title(
                            canvas,
                            step_title,
                            face_box=face_box,
                            state=behind_state,
                            cut_reset=cut_reset,
                        )

                if effects_cfg.has_any_effect():
                    is_burst = any(abs(t_out - ct) <= 0.26 for ct in cut_out_times)
                    canvas = effects_proc.apply_to_frame(
                        canvas,
                        out_frame_idx,
                        t_out,
                        is_transition_burst=is_burst,
                    )

                reveal_mark = None
                if screen_reveal is not None:
                    # Inspect the actual plate after geometric effects, rather
                    # than painting a tracked position from before gate weave.
                    frame_center = t_out + .5 / out_fps
                    block_reveal = (
                        top_overlay is not None or attr_overlay is not None
                        or bool(hook_text and hook_style != "none" and t_out < hook_duration_sec)
                        or bool(offer and offer.start_sec <= frame_center and t_out < offer.end_sec)
                        or any(v.start_sec <= frame_center and t_out <= v.end_sec for v in vox_events)
                        or reveal_has_editorial_conflict(
                            editorial_plan.editorial_events if editorial_plan is not None else (),
                            t_out,
                            depth_title_in_paint=(
                                behind_title_rgba is not None and behind_start <= frame_center and t_out < behind_end
                            ),
                            frame_center=frame_center,
                        )
                    )
                    protected_caption_bands = (
                        tuple(PixelBox(0, y, target_w, y+sub_strip_h)
                              for y in {initial_caption_y, sub_y0}) if chunks else ()
                    )
                    reveal_mark = screen_reveal.observe(
                        canvas, out_frame_idx,
                        cut=cut_reset or out_frame_idx in reveal_cut_frames or keep_index != reveal_previous_keep,
                        blocked=block_reveal, protected=protected_caption_bands,
                    )
                    reveal_previous_keep = keep_index

                # Same native plate for editable captions and for the browser
                # alpha caption layer. The browser lane makes no new decisions.
                if reveal_mark is not None:
                    paint_reveal(canvas, reveal_mark)

                active_stage_item: tuple[int, EditorialEvent] | None = None
                active_ledger_item: tuple[int, EditorialEvent] | None = None
                active_counter_item: tuple[int, EditorialEvent] | None = None
                motion_overlays_allowed = (
                    editorial_plan is not None
                    and vis["overlay_allowed"]
                    and not effects_cfg.preserve_original_edit
                )
                if motion_overlays_allowed and editorial_plan is not None:
                    if vis["stage_header_enabled"]:
                        diag_match = next(
                            (
                                (idx, ev)
                                for idx, ev in enumerate(editorial_plan.editorial_events)
                                if ev.kind == "diagram"
                                and (ev.payload or {}).get("vox_kind") != "folder_diagram"
                                and ev.start <= t_out < ev.end
                            ),
                            None,
                        )
                        title_match = next(
                            (
                                (idx, ev)
                                for idx, ev in enumerate(editorial_plan.editorial_events)
                                if ev.kind == "title" and ev.start <= t_out < ev.end
                            ),
                            None,
                        )
                        active_stage_item = diag_match or title_match
                    if (
                        vis["analytical_ledger_enabled"]
                        and eff_shot is not None
                        and eff_shot.shot_type == "wide_twoshot"
                        and vis["wide_framing_mode"] == "editorial_stage"
                    ):
                        active_ledger_item = next(
                            (
                                (idx, ev)
                                for idx, ev in enumerate(editorial_plan.editorial_events)
                                if ev.kind == "ledger" and ev.start <= t_out < ev.end
                            ),
                            None,
                        )
                    if vis["numeric_counter_enabled"]:
                        active_counter_item = next(
                            (
                                (idx, ev)
                                for idx, ev in enumerate(editorial_plan.editorial_events)
                                if ev.kind == "diagram"
                                and (ev.payload or {}).get("vox_kind") != "folder_diagram"
                                and ev.start <= t_out < ev.end
                            ),
                            None,
                        )

                stage_owns_title = bool(motion_overlays_allowed and vis["stage_header_enabled"])
                motion_handles_diagram = bool(
                    (active_stage_item is not None and active_stage_item[1].kind == "diagram")
                    or active_counter_item is not None
                )

                hook_ov = None if (stage_owns_title or (browser_layer and sub_style != "studio_podcast")) else _get_hook_overlay(t_out)
                if hook_ov is not None:
                    _blend(canvas, hook_ov, 0)

                if active_stage_item is not None:
                    sh_ov = _get_motion_overlay("stage_header", active_stage_item[0], active_stage_item[1], t_out)
                    if sh_ov is not None:
                        _blend(canvas, sh_ov, 0)

                if active_ledger_item is not None:
                    lg_ov = _get_motion_overlay("ledger", active_ledger_item[0], active_ledger_item[1], t_out)
                    if lg_ov is not None:
                        _blend(canvas, lg_ov, 0)

                if active_counter_item is not None:
                    nc_ov = _get_motion_overlay("numeric_counter", active_counter_item[0], active_counter_item[1], t_out)
                    if nc_ov is not None:
                        _blend(canvas, nc_ov, 0)

                if offer and offer.start_sec <= t_out < offer.end_sec and not motion_handles_diagram:
                    canvas = blend_offer_support(
                        canvas, offer, t_out, safe_left=scaled_sz.left_px,
                        safe_right=target_w-scaled_sz.right_px, safe_bottom=scaled_sz.bottom_px,
                        protected_bottom=protected_bottom,
                    )
                elif vox_events:
                    for v_idx, v_ev in enumerate(vox_events):
                        if v_ev.start_sec <= t_out <= v_ev.end_sec:
                            if motion_handles_diagram and v_ev.kind != "folder_diagram":
                                continue
                            q_step = out_frame_idx if v_ev.kind == "offer_terms" else int(round((t_out - v_ev.start_sec) * 18.0))
                            v_key = (v_idx, q_step)
                            if v_key not in vox_cache:
                                if len(vox_cache) > 12:
                                    vox_cache.clear()
                                v_rgba = render_vox_callout_overlay(
                                    target_w,
                                    target_h,
                                    v_ev,
                                    t_out,
                                    protected_bottom=protected_bottom,
                                    safe_top=scaled_sz.top_px + int(round(20 * scale_factor)),
                                    scale_factor=scale_factor,
                                )
                                vox_cache[v_key] = _prepare_cached_overlay(v_rgba) if v_rgba is not None else None
                            v_ov = vox_cache[v_key]
                            if v_ov is not None:
                                _blend(canvas, v_ov, 0)
                            break

                if top_overlay is not None:
                    _blend(canvas, top_overlay)
                if attr_overlay is not None:
                    _blend(canvas, attr_overlay)

                caption_y = sub_y0
                offer_active = (
                    offer is not None
                    and offer.start_sec <= t_out < offer.end_sec
                    and not motion_handles_diagram
                )
                if offer_active or pair_active:
                    caption_y = min(max_safe_sub_y0, round(target_h * CAPTION_LANE) - sub_strip_h//2)
                if out_frame_idx % 6 == 0:
                    ly0, ly1, lx0, lx1 = _subtitle_luma_bounds(
                        caption_y,
                        min(target_h, caption_y + sub_strip_h),
                        scaled_sz.left_px,
                        max(scaled_sz.left_px + 40, target_w - scaled_sz.right_px),
                        is_single_word=is_single_word,
                    )
                    last_bg_luma = sample_region_luminance(canvas, ly0, ly1, lx0, lx1)
                # Resolve single-word visibility at the center of the presented frame.
                caption_time = t_out + 0.5 / out_fps if is_single_word else t_out
                sub_ov = None if browser_layer else _get_subtitle_overlay(caption_time, last_bg_luma)
                if sub_ov is not None:
                    if is_single_word or sub_style in clean_single_styles:
                        shade_behind_glyphs(canvas, sub_ov, caption_y)
                    _blend(canvas, sub_ov, caption_y)

                enc_proc.stdin.write(memoryview(canvas).cast("B"))
                out_frame_idx += 1
                if progress_cb and out_frame_idx % max(1, total_expected_out_frames // 6) == 0:
                    pct = min(92.0, 60.0 + 30.0 * (out_frame_idx / total_expected_out_frames))
                    progress_cb(pct, "encoding_frames")

            enc_proc.stdin.close()
            dec_proc.wait(timeout=30)
            enc_proc.wait(timeout=120)
        except BrokenPipeError as exc:
            enc_log.seek(0)
            raise RuntimeError(f"Encoder stopped ({caps.video_encoder}): {enc_log.read()[-600:].decode(errors='replace')}") from exc

        for proc, log in ((dec_proc, dec_log), (enc_proc, enc_log)):
            if proc.returncode:
                log.seek(0)
                raise RuntimeError(f"FFmpeg failed: {log.read()[-600:].decode(errors='replace')}")
        if not out_frame_idx or abs(out_frame_idx - total_expected_out_frames) > 2:
            raise ValueError("Incomplete video decode. Check source integrity and the trim range.")
        if screen_reveal is not None and editorial_plan is not None:
            screen_reveal.finish(min(out_duration, out_frame_idx/out_fps))
            editorial_plan.editorial_events.extend(screen_reveal.events)
        out_probe = probe_media(tmp_mp4, caps.ffprobe_path)
        tmp_mp4.replace(out_mp4)
        if eff_quality == "final":
            stale_draft = self.settings.renders_dir / f"clip_{clip_id}_draft.mp4"
            if stale_draft.exists():
                stale_draft.unlink(missing_ok=True)

        # Generate thumbnail cleanly
        thumb_t = min(max(0.1, out_probe.duration_sec * 0.2), max(0.1, out_probe.duration_sec - 0.1))
        subprocess.run(
            [
                ffmpeg, "-y",
                "-ss", f"{thumb_t:.2f}",
                "-i", str(out_mp4),
                "-frames:v", "1",
                "-vf", "scale=360:-2",
                str(thumb_path),
            ],
            capture_output=True,
            env=child_env, timeout=20,
        )

        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} disappeared during render.")
            clip.render_status = "rendered"
            clip.render_quality = eff_quality
            clip.output_video_path = str(out_mp4)
            clip.thumbnail_path = str(thumb_path) if thumb_path.exists() else None
            clip.rendered_duration_sec = round(out_probe.duration_sec, 3)
            clip.rendered_width = out_probe.width
            clip.rendered_height = out_probe.height
            clip.encoder_used = caps.video_encoder
            clip.render_error = None
            clip.processing_time_sec = round(
                float(getattr(clip, "processing_time_sec", 0.0) or 0.0) + (_time.perf_counter() - _t_render_start),
                3,
            )
            # Store remapped words in captions_override_json on first render so Review UI can inspect/edit exact sync
            if clip.captions_override_json is None:
                clip.captions_override_json = json.dumps(remapped_words, ensure_ascii=False)
            # Re-render invalidates prior approval so human review re-verifies compliance!
            if clip.review_status == "approved":
                clip.review_status = "pending_review"
                clip.approved_by = None
                clip.approved_at = None

        gc.collect()

        if progress_cb:
            progress_cb(100.0, "render_complete")

        return {
            "clip_id": clip_id,
            "render_quality": eff_quality,
            "output_video_path": str(out_mp4),
            "duration_sec": round(out_probe.duration_sec, 3),
            "width": out_probe.width,
            "height": out_probe.height,
            "encoder_used": caps.video_encoder,
            "layout_used": (
                "gaming_facecam_split"
                if use_gaming_split
                else (
                    "split_screen"
                    if use_split_screen
                    else ("auto_podcast_director" if podcast_shots else "single_speaker")
                )
            ),
            "frames_rendered": out_frame_idx,
            "graphics_renderer": "browser" if browser_layer else "editorial",
            "graphics_warning": graphics_warning,
            "editorial_plan": editorial_plan.model_dump() if editorial_plan else None,
            "podcast_shots": [
                {
                    "start": s.out_start,
                    "end": s.out_end,
                    "type": s.shot_type,
                    "zoom": f"{s.zoom_start}->{s.zoom_end}",
                    "reason": s.reason,
                }
                for s in podcast_shots
            ],
            "vox_callouts_count": len(vox_events),
            "editing_stages": [
                {"stage": 1, "name": "source_analysis", "detail": f"{probe.width}x{probe.height}@{out_fps}fps, HDR={probe.is_hdr}, banner_detected={bool(podcast_plan and podcast_plan['banner']['detected'])}"},
                {"stage": 2, "name": "narrative_window", "detail": f"{trim_start:.2f}s->{trim_end:.2f}s ({len(words_for_captions)} spoken tokens)"},
                {"stage": 3, "name": "content_pacing", "detail": f"{len(keep_segments)} keep segment(s), remove_silence={remove_silence}"},
                {"stage": 4, "name": "camera_framing", "detail": f"{len(podcast_shots)} podcast shot(s)" if podcast_shots else ("split_screen" if use_split_screen else "single_speaker")},
                {"stage": 5, "name": "captions_and_hook", "detail": f"style={sub_style}, mode={vis['caption_mode']}, chunks={len(chunks)}, hook={'yes' if hook_text else 'no'}"},
                {"stage": 6, "name": "visual_storytelling", "detail": f"{len(vox_events)} Vox grounded callout(s), broll={bool(has_broll)}"},
                {"stage": 7, "name": "effects_and_transitions", "detail": f"grade={effects_cfg.color_grade_preset}, grain={effects_cfg.film_grain_intensity}, burns={len(beat_times)}"},
                {"stage": 8, "name": "sound_and_mix", "detail": f"sfx={sound_cfg.sound_design_enabled}, eq={sound_cfg.dialogue_enhance}, loudnorm={loudnorm_enabled}"},
                {"stage": 9, "name": "color_and_encode", "detail": f"bt709 {caps.video_encoder} {target_w}x{target_h}"},
                {"stage": 10, "name": "output_verified", "detail": f"{out_probe.duration_sec:.2f}s ready for human review & QC"},
            ],
        }

    @staticmethod
    def _crop_vertical_frame(
        frame: np.ndarray,
        cx: float,
        target_w: int,
        target_h: int,
        dec_w: int,
        dec_h: int,
        crop_w: int,
        crop_h: int,
        zoom: float = 1.0,
        crop_bottom_limit: float = 1.0,
        letterbox_bounds: tuple[float, float] | None = None,
    ) -> np.ndarray:
        y_top, y_bot = resolve_active_vertical_bounds(
            frame,
            letterbox_bounds,
            crop_bottom_limit=crop_bottom_limit,
        )
        active_h = max(2, y_bot - y_top)
        if active_h < dec_h:
            zh = min(active_h, max(2, int(round((active_h / zoom) / 2.0)) * 2))
            zw = min(dec_w, max(2, int(round((zh * target_w / target_h) / 2.0)) * 2))
            y_anchor = 0.28 if crop_bottom_limit < 1.0 else 0.32
            y0 = y_top + max(0, min(active_h - zh, int(round((active_h - zh) * y_anchor))))
        else:
            zw = min(dec_w, max(2, int(round((crop_w / zoom) / 2.0)) * 2))
            zh = min(dec_h, max(2, int(round((crop_h / zoom) / 2.0)) * 2))
            y0 = max(0, min(dec_h - zh, int(round((dec_h - zh) * 0.35))))
        x_center = int(round(cx * dec_w))
        x0 = max(0, min(dec_w - zw, x_center - zw // 2))
        cropped = frame[y0 : y0 + zh, x0 : x0 + zw]
        if cropped.shape[1] != target_w or cropped.shape[0] != target_h:
            if dec_w / max(1, dec_h) < (target_w / target_h) * 0.95:
                scale_fit = min(target_w / cropped.shape[1], target_h / cropped.shape[0])
                nw = max(2, int(cropped.shape[1] * scale_fit))
                nh = max(2, int(cropped.shape[0] * scale_fit))
                resized = cv2.resize(cropped, (nw, nh), interpolation=cv2.INTER_LINEAR)
                canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
                px = (target_w - nw) // 2
                py = (target_h - nh) // 2
                canvas[py : py + nh, px : px + nw] = resized
                return canvas
            return cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
        return cropped.copy()

    def render_preview_frame(
        self,
        clip_id: int,
        *,
        time_offset_sec: float | None = None,
        template_id: int | None = None,
        subtitle_style: str | None = None,
        hook_text: str | None = None,
        hook_style: str | None = None,
        hook_duration_sec: float | None = None,
        style_overrides: dict[str, Any] | None = None,
        preview_text: str | None = None,
        preview_width: int = 540,
        preview_film_burn: bool = False,
    ) -> bytes:
        """Render a single live JPEG frame for Style Studio without full MP4 re-encoding."""
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            if not src:
                raise KeyError(f"Source {clip.source_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            eff_tpl_id = template_id if template_id is not None else clip.template_id
            tpl = session.get(EditingTemplate, eff_tpl_id) if eff_tpl_id else None
            if not tpl:
                tpl = session.scalar(select(EditingTemplate).where(EditingTemplate.is_default.is_(True)))
            segments = session.scalars(
                select(TranscriptSegment)
                .where(
                    TranscriptSegment.source_id == src.id,
                    TranscriptSegment.end_sec >= clip.trim_start_sec,
                    TranscriptSegment.start_sec <= clip.trim_end_sec,
                )
                .order_by(TranscriptSegment.segment_index.asc())
            ).all()
            video_path = verify_source_file(src)
            trim_start = max(0.0, float(clip.trim_start_sec))
            trim_end = min(float(src.duration_sec or clip.trim_end_sec), float(clip.trim_end_sec))
            words = [word for seg in segments for word in json.loads(seg.words_json or "[]")]
            crop_mode = clip.crop_mode
            crop_x_bias = float(clip.crop_x_bias or 0.0)
            merged_ov = dict(style_overrides or {})
            if subtitle_style:
                merged_ov["subtitle_style"] = subtitle_style
            vis = self._resolve_clip_visual_config(tpl, clip, campaign, override_dict=merged_ov)
            keeps, remapped = compute_keep_segments(
                words, Path(src.audio_wav_path) if src.audio_wav_path else None, trim_start, trim_end,
                remove_silence=bool(clip.remove_silence) and not vis["effects"].preserve_original_edit,
                source_time_gaps=vis["source_time_gaps"],
                min_silence_ms=tpl.min_silence_ms if tpl else 750,
                silence_threshold_db=tpl.silence_threshold_db if tpl else -38.0,
                pad_ms=tpl.silence_pad_ms if tpl else 160,
            )
            dur = keeps[-1].out_end
            src_fps = float(src.fps or 30.0)
            t_off = float(time_offset_sec) if time_offset_sec is not None else min(1.4, dur * 0.25)
            t_off = max(0.0, min(max(0.0, dur - 1 / max(1, src_fps)), t_off))
            keep = next((part for part in keeps if t_off < part.out_end), keeps[-1])
            source_time = keep.src_start + t_off - keep.out_start
            eff_hook_text = (hook_text if hook_text is not None else vis["hook_text"] or "").strip()
            eff_hook_style = (hook_style or vis["hook_style"]) if vis["overlay_allowed"] else "none"
            eff_hook_dur = float(hook_duration_sec) if hook_duration_sec is not None else vis["hook_duration_sec"]
            disclosure_text = clip.disclosure_text_override
            if disclosure_text is None and campaign and campaign.disclosure_required:
                disclosure_text = campaign.disclosure_text
            show_disclosure = tpl.show_disclosure_overlay if tpl else True
            if not show_disclosure and not (campaign and campaign.disclosure_required):
                disclosure_text = None
            disclosure_pos = tpl.disclosure_position if tpl else "top_left"
            brand_badge = tpl.brand_badge_text if (tpl and vis["overlay_allowed"]) else None
            platform_target = (
                campaign.platform
                if (campaign and campaign.platform in PLATFORM_SAFE_ZONES)
                else getattr(clip, "platform_target", "universal_vertical")
            )
            captions_override = json.loads(clip.captions_override_json) if clip.captions_override_json else None

        scale_factor = max(0.35, min(1.0, float(preview_width) / 1080.0))
        target_w = max(180, (int(round(1080 * scale_factor)) // 2) * 2)
        target_h = max(320, (int(round(1920 * scale_factor)) // 2) * 2)

        cap = cv2.VideoCapture(str(video_path))
        try:
            cap.set(cv2.CAP_PROP_POS_MSEC, source_time * 1000.0)
            ok, frame = cap.read()
        finally:
            cap.release()
        if not ok or frame is None:
            raise ValueError("Could not decode this preview frame. Check the source file.")

        dec_h, dec_w = frame.shape[:2]
        preview_lb_bounds = (
            _sample_letterbox_bounds(
                video_path,
                [float(trim_start + (trim_end - trim_start) * f) for f in (0.1, 0.3, 0.5, 0.7, 0.9)],
            )
            if dec_w > dec_h
            else None
        )
        preview_podcast_plan = None
        preview_shot = None
        preview_pip_info: dict[str, Any] = {"is_pip": False, "pip_rect": None, "screen_mode": "fill_center"}
        preview_facecam_box: tuple[float, float, float, float] | None = None
        if dec_w > dec_h and crop_mode in {"gaming_facecam_top", "auto_layout", "auto_active_speaker", "single_speaker"}:
            haar_xml_p = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            haar_p = cv2.CascadeClassifier(str(haar_xml_p)) if haar_xml_p.exists() else None
            if haar_p is not None and not haar_p.empty():
                gray_p = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                p_boxes = haar_p.detectMultiScale(gray_p, 1.1, 4, minSize=(max(20, dec_w // 28), max(20, dec_w // 28)))
                p_corners: list[tuple[float, float, float, float]] = []
                for bx, by, bw, bh in p_boxes:
                    fcx = (bx + bw * 0.5) / max(1, dec_w)
                    fcy = (by + bh * 0.5) / max(1, dec_h)
                    fw_n = bw / max(1, dec_w)
                    fh_n = bh / max(1, dec_h)
                    if (fw_n * fh_n) <= 0.09 and (fcx < 0.34 or fcx > 0.66) and (fcy < 0.38 or fcy > 0.62):
                        p_corners.append((float(fcx), float(fcy), float(fw_n), float(fh_n)))
                if p_corners:
                    preview_facecam_box = p_corners[0]
                    cap2 = cv2.VideoCapture(str(video_path))
                    try:
                        cap2.set(cv2.CAP_PROP_POS_MSEC, min(float(trim_end), source_time + 0.5) * 1000.0)
                        ok2, frame2 = cap2.read()
                    finally:
                        cap2.release()
                    frames_pip = [frame, frame2] if (ok2 and frame2 is not None) else [frame, frame]
                    preview_pip_info = detect_corner_pip_and_screen_mode(frames_pip, p_corners)
        preview_is_pip_split = (
            crop_mode == "gaming_facecam_top"
            or (crop_mode == "auto_layout" and preview_facecam_box is not None and dec_w > dec_h)
            or (
                crop_mode in {"auto_active_speaker", "single_speaker"}
                and bool(preview_pip_info["is_pip"])
                and dec_w > dec_h
            )
        )
        preview_pip_mode = str(preview_pip_info["screen_mode"])
        manual_pair = vis["wide_portrait"]
        pair_active = manual_pair is not None and manual_pair.includes(source_time)
        if pair_active:
            canvas = manual_pair.compose(frame,target_w,target_h)
        elif preview_is_pip_split:
            canvas = _compose_gaming_split_frame(
                frame,
                preview_facecam_box,
                0.5 + crop_x_bias * 0.25,
                target_w,
                target_h,
                pip_rect=preview_pip_info.get("pip_rect"),
                screen_mode=preview_pip_mode,
                letterbox_bounds=preview_lb_bounds,
            )
        elif crop_mode == "split_screen":
            canvas = _compose_dual_split_frame(
                frame,
                0.28,
                0.72,
                target_w,
                target_h,
                letterbox_bounds=preview_lb_bounds,
            )
        elif crop_mode == "auto_podcast_director" and dec_w >= dec_h:
            from clipflow.core.reference_dna import detect_persistent_lower_banner

            banner_info = detect_persistent_lower_banner(
                video_path,
                [max(0.0, source_time - 1.2), source_time],
            )
            haar_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            haar = cv2.CascadeClassifier(str(haar_xml)) if haar_xml.exists() else None
            detected_centers: list[tuple[float, float, float]] = []
            if haar is not None and not haar.empty():
                gray_f = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                boxes = haar.detectMultiScale(gray_f, 1.12, 4, minSize=(max(24, dec_w // 28), max(24, dec_w // 28)))
                for bx, by, bw, bh in boxes:
                    fcx = (bx + bw * 0.5) / max(1, dec_w)
                    fcy = (by + bh * 0.45) / max(1, dec_h)
                    fh = bh / max(1, dec_h)
                    if all(abs(fcx - old[0]) > 0.14 for old in detected_centers):
                        detected_centers.append((fcx, fcy, fh))
                detected_centers.sort(key=lambda item: item[0])
            shot_type = "wide_twoshot" if len(detected_centers) >= 2 else ("single_closeup" if detected_centers else "wide_twoshot")
            preview_shot = PodcastShot(
                0.0,
                max(1.0, dur),
                shot_type,
                0.5,
                1.0,
                1.0,
                1.0,
                "Preview frame",
                wide_framing_mode=vis["wide_framing_mode"],
            )
            preview_samples = (
                [
                    (round(k * 0.5, 2), True, [(c[0], c[1], c[2], 0.05) for c in detected_centers[:2]])
                    for k in range(int(max(1.0, dur) / 0.5) + 2)
                ]
                if detected_centers
                else []
            )
            preview_podcast_plan = {
                "banner": banner_info,
                "face_centers": detected_centers[:2],
                "shots": [preview_shot],
                "wide_framing_mode": vis["wide_framing_mode"],
                "letterbox_bounds": preview_lb_bounds,
                **({"speaker_samples": preview_samples} if preview_samples else {}),
            }
            canvas = compose_podcast(
                frame,
                preview_podcast_plan,
                preview_shot,
                target_w,
                target_h,
                t_out=t_off,
                wide_framing_mode=vis["wide_framing_mode"],
            )
        else:
            haar_xml_slate = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
            slate_haar_prev = cv2.CascadeClassifier(str(haar_xml_slate)) if haar_xml_slate.exists() else None
            pillarbox_span_prev = (
                detect_pillarboxed_insert_bounds(frame, letterbox_bounds=preview_lb_bounds)
                if (dec_w > dec_h and crop_mode not in {"left", "right", "custom"})
                else None
            )
            if pillarbox_span_prev is not None:
                canvas = compose_pillarbox_fit_frame(
                    frame,
                    pillarbox_span_prev[0],
                    pillarbox_span_prev[1],
                    target_w,
                    target_h,
                    letterbox_bounds=preview_lb_bounds,
                )
            elif (
                dec_w > dec_h
                and crop_mode not in {"left", "right", "custom"}
                and is_wide_graphic_slate(frame, letterbox_bounds=preview_lb_bounds)
                and not _frame_has_face_guard(frame, slate_haar_prev)
            ):
                canvas = compose_wide_fit_frame(
                    frame,
                    target_w,
                    target_h,
                    letterbox_bounds=preview_lb_bounds,
                    backdrop_gain=0.12,
                )
            else:
                crop_h = dec_h
                crop_w = min(dec_w, max(2, int(round((crop_h * target_w / target_h) / 2.0)) * 2))
                cx = 0.28 if crop_mode == "left" else (0.72 if crop_mode == "right" else max(0.0, min(1.0, 0.5 + crop_x_bias * 0.35)))
                canvas = self._crop_vertical_frame(
                    frame,
                    cx,
                    target_w,
                    target_h,
                    dec_w,
                    dec_h,
                    crop_w,
                    crop_h,
                    zoom=1.0,
                    letterbox_bounds=preview_lb_bounds,
                )

        effects_cfg: EffectsConfig = vis["effects"]
        if effects_cfg.has_any_effect():
            proc = EffectsProcessor(target_w, target_h, 24.0, dur, effects_cfg, beat_times=[t_off] if preview_film_burn else [])
            canvas = proc.apply_to_frame(canvas, 0, t_off, force_burn_preview=preview_film_burn)

        safe_zone = get_platform_safe_zone(platform_target)
        scaled_sz = _scale_safe_zone(safe_zone, scale_factor)

        offer = None
        if (vis["subtitle_style"] == "studio_podcast" and vis["vox_callouts_enabled"]
                and vis["overlay_allowed"] and not effects_cfg.preserve_original_edit):
            offer = plan_offer_support(captions_override if captions_override is not None else remapped, dur)
        offer_active = offer is not None and offer.start_sec <= t_off < offer.end_sec
        if offer_active:
            banner = preview_podcast_plan["banner"] if preview_podcast_plan else None
            protected = 0
            if banner and banner["detected"]:
                usable = int(dec_h * max(.5,banner["banner_top_pct"]-.015))
                protected = round((dec_h-usable)*target_w/dec_w)
            canvas = blend_offer_support(
                canvas, offer, t_off, safe_left=scaled_sz.left_px,
                safe_right=target_w-scaled_sz.right_px, safe_bottom=scaled_sz.bottom_px,
                protected_bottom=protected,
            )

        is_single_word = (
            vis["caption_mode"] == "single_word"
            or vis["max_words_per_line"] == 1
            or (vis["caption_mode"] == "auto" and vis["subtitle_style"] in SINGLE_WORD_STYLES)
        )
        preview_fps = min(24.0, max(15.0, src_fps))
        sub_strip_h = (
            max(72, int(round(128 * scale_factor)))
            if is_single_word
            else max(110, int(round(320 * scale_factor)))
        )

        preview_hook_y_pct = (
            (0.328 if preview_pip_mode == "fit_screen" else 0.355)
            if preview_is_pip_split
            else (0.48 if (preview_podcast_plan is not None and vis["wide_framing_mode"] in {"auto", "dual_stack"}) else 0.125)
        )
        browser_preview = False
        if not offer and vis["graphics_renderer"] == "browser":
            words = captions_override if captions_override is not None else remapped
            if preview_text and preview_text.strip():
                words = [{"word": word, "start": t_off+i*.35, "end": t_off+(i+1)*.35}
                         for i, word in enumerate(preview_text.split())]
            groups = _group_word_chunks(words, max_words=vis["max_words_per_line"], style=vis["subtitle_style"], caption_mode=vis["caption_mode"])
            min_y = scaled_sz.top_px + round(120*scale_factor)
            max_y = max(min_y, target_h-scaled_sz.bottom_px-sub_strip_h)
            y = vis["subtitle_position_y_pct"]
            if preview_is_pip_split:
                y = max(y, 0.745 if preview_pip_mode == "fit_screen" else 0.72)
            y = (max(min_y, min(max_y, int(target_h*y)-sub_strip_h//2))+sub_strip_h/2)/target_h
            fps = preview_fps
            spec = dict(**self._graphics_type(vis), width=target_w, height=target_h, fps=fps, frames=[int(t_off*fps)],
                        hook_text=eff_hook_text if eff_hook_style != "none" and vis["subtitle_style"] != "studio_podcast" else "", hook_duration_sec=eff_hook_dur,
                        hook_position_y_pct=preview_hook_y_pct,
                        subtitle_position_y_pct=y, groups=groups if not tpl or tpl.subtitle_enabled else [])
            try:
                with TemporaryDirectory(prefix="clipflow-preview-") as scratch, TemporaryFile() as png:
                    browser_frames(spec, png, scratch)
                    png.seek(0)
                    with Image.open(png) as overlay:
                        _blend(canvas, _prepare_cached_overlay(overlay.convert("RGBA")))
                browser_preview = True
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                logger.warning("Browser preview unavailable; using editorial captions: %s", exc)

        if eff_hook_style != "none" and vis["subtitle_style"] == "studio_podcast":
            title = editorial_headline(eff_hook_text, t_off, eff_hook_dur, target_w, target_h, scaled_sz.left_px,
                                      target_w-scaled_sz.right_px, target_h-scaled_sz.bottom_px)
            if title is not None:
                _blend(canvas, _prepare_cached_overlay(title))
        elif not browser_preview and eff_hook_text and eff_hook_style != "none" and eff_hook_dur > 0.0 and t_off < eff_hook_dur:
            rgba_hook = render_hook_overlay(
                target_w,
                target_h,
                eff_hook_text,
                eff_hook_style,
                t_out=t_off,
                hook_duration_sec=eff_hook_dur,
                safe_left=scaled_sz.left_px,
                safe_right=max(scaled_sz.left_px + 120, target_w - scaled_sz.right_px),
                safe_top=scaled_sz.top_px + int(round(44 * scale_factor)),
                scale_factor=scale_factor,
                font_family=vis["font_family"],
                secondary_font_family=vis["secondary_font_family"],
                primary_color=vis["subtitle_primary_color"],
                accent_color=vis["subtitle_highlight_color"],
                y_anchor_pct=preview_hook_y_pct if preview_is_pip_split else None,
            )
            if rgba_hook is not None:
                _blend(canvas, _prepare_cached_overlay(rgba_hook), 0)

        top_overlay = _render_top_overlay_strip(
            target_w,
            disclosure_text,
            brand_badge,
            disclosure_pos,
            safe_zone=safe_zone,
            scale_factor=scale_factor,
        )
        if top_overlay is not None:
            _blend(canvas, top_overlay)
        if (
            vis["overlay_allowed"]
            and not effects_cfg.preserve_original_edit
            and vis.get("source_attribution")
            and not brand_badge
        ):
            attr_ov = _render_source_attribution_overlay(
                target_w,
                vis["source_attribution"],
                safe_zone=safe_zone,
                scale_factor=scale_factor,
            )
            if attr_ov is not None:
                _blend(canvas, attr_ov)

        # Show an explicit preview phrase or the caption active on the edited timeline.
        sample_t = t_off + 0.5 / preview_fps if is_single_word else t_off
        if preview_text and preview_text.strip():
            custom_words = [
                {"word": w, "start": i * 0.35, "end": (i + 1) * 0.35}
                for i, w in enumerate(preview_text.strip().split())
            ]
            if is_single_word:
                preview_chunks = _group_word_chunks(
                    custom_words,
                    max_words=vis["max_words_per_line"],
                    style=vis["subtitle_style"],
                    caption_mode=vis["caption_mode"],
                )
                chosen_chunk = preview_chunks[0] if preview_chunks else None
            else:
                chosen_chunk = {
                    "start": 0.0,
                    "end": max(1.0, len(custom_words) * 0.35),
                    "words": custom_words,
                }
        else:
            words = captions_override if captions_override is not None else remapped
            if words:
                words = repair_word_timings(words, min_duration_sec=0.12, max_end_sec=dur)
            chunks = _group_word_chunks(
                words,
                max_words=vis["max_words_per_line"],
                style=vis["subtitle_style"],
                caption_mode=vis["caption_mode"],
            )
            chosen_chunk = next(
                (
                    c
                    for c in chunks
                    if c["start"] - (0 if c.get("single") else 0.08)
                    <= sample_t
                    < c["end"] + (0 if c.get("single") else 0.12)
                ),
                None,
            )

        clean_single_styles = {
            "studio_podcast",
            "modern_podcast",
            "cinematic_editorial",
            "emotional_storytelling",
            "luxury_editorial",
            "documentary",
            "kinetic_typography",
            "minimalist",
        }
        if not browser_preview and chosen_chunk and (tpl is None or tpl.subtitle_enabled):
            min_sub_top = scaled_sz.top_px + int(round(120 * scale_factor))
            max_safe_sub_y0 = max(min_sub_top, target_h - scaled_sz.bottom_px - sub_strip_h)
            position = CAPTION_LANE if offer_active or pair_active else vis["subtitle_position_y_pct"]
            if (
                not offer_active
                and not pair_active
                and preview_podcast_plan is not None
                and preview_shot is not None
                and not vis.get("has_explicit_sub_y")
                and (is_single_word or vis["subtitle_style"] in clean_single_styles)
            ):
                p_lanes = caption_lanes(
                    video_path,
                    preview_podcast_plan,
                    keeps,
                    wide_framing_mode=vis["wide_framing_mode"],
                )
                if preview_shot in p_lanes:
                    position = p_lanes[preview_shot]
            sub_y0 = max(min_sub_top, min(max_safe_sub_y0, round(target_h * position) - sub_strip_h // 2))
            ly0, ly1, lx0, lx1 = _subtitle_luma_bounds(
                sub_y0,
                min(target_h, sub_y0 + sub_strip_h),
                scaled_sz.left_px,
                max(scaled_sz.left_px + 40, target_w - scaled_sz.right_px),
                is_single_word=is_single_word,
            )
            bg_luma = sample_region_luminance(canvas, ly0, ly1, lx0, lx1)
            w_idx = 0
            for wi, w in enumerate(chosen_chunk["words"]):
                if sample_t >= float(w.get("start", 0.0)):
                    w_idx = wi
            sub_ov = _render_subtitle_strip(
                target_w,
                sub_strip_h,
                chosen_chunk["words"],
                w_idx,
                vis["subtitle_style"],
                vis["subtitle_font_size"],
                vis["subtitle_primary_color"],
                vis["subtitle_highlight_color"],
                safe_zone=safe_zone,
                scale_factor=scale_factor,
                font_family=vis["font_family"],
                secondary_font_family=vis["secondary_font_family"],
                font_weight=vis["font_weight"],
                letter_spacing=vis["letter_spacing"],
                line_spacing=vis["line_spacing"],
                subtitle_animation=vis["subtitle_animation"],
                anim_progress=1.0,
                bg_luminance=bg_luma,
                auto_contrast=vis["caption_auto_contrast"],
            )
            if is_single_word or vis["subtitle_style"] in clean_single_styles:
                shade_behind_glyphs(canvas, sub_ov, sub_y0)
            _blend(canvas, sub_ov, sub_y0)

        ok_enc, buf = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok_enc:
            raise RuntimeError("Failed to encode live preview frame.")
        return bytes(buf)

    def get_clip_waveform(self, clip_id: int, bins: int = 120) -> dict[str, Any]:
        """Compute normalized waveform peaks, keep segments, and planned SFX events for timeline UI."""
        eff_bins = max(24, min(400, int(bins)))
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            if not src:
                raise KeyError(f"Source {clip.source_id} not found.")
            tpl = session.get(EditingTemplate, clip.template_id) if clip.template_id else None
            if not tpl:
                tpl = session.scalar(select(EditingTemplate).where(EditingTemplate.is_default.is_(True)))
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            vis = self._resolve_clip_visual_config(tpl, clip, campaign)
            segments = session.scalars(
                select(TranscriptSegment)
                .where(
                    TranscriptSegment.source_id == src.id,
                    TranscriptSegment.end_sec >= clip.trim_start_sec,
                    TranscriptSegment.start_sec <= clip.trim_end_sec,
                )
                .order_by(TranscriptSegment.segment_index)
            )
            words = [w for seg in segments for w in json.loads(seg.words_json or "[]")]
            wav_path = Path(src.audio_wav_path) if src.audio_wav_path else None
            keeps, remapped = compute_keep_segments(
                words,
                wav_path,
                clip.trim_start_sec,
                clip.trim_end_sec,
                remove_silence=bool(clip.remove_silence) and not vis["effects"].preserve_original_edit,
                source_time_gaps=vis["source_time_gaps"],
                min_silence_ms=tpl.min_silence_ms if tpl else 750,
                silence_threshold_db=tpl.silence_threshold_db if tpl else -38.0,
                pad_ms=tpl.silence_pad_ms if tpl else 160,
            )
            if clip.captions_override_json:
                remapped = json.loads(clip.captions_override_json)
            trim_s = float(clip.trim_start_sec)
            trim_e = float(clip.trim_end_sec)
            out_dur = max(0.2, float(keeps[-1].out_end if keeps else (trim_e - trim_s)))
            raw_samples: np.ndarray | None = None
            if wav_path and wav_path.exists():
                try:
                    with wave.open(str(wav_path), "rb") as wf:
                        sr = wf.getframerate()
                        ch = max(1, wf.getnchannels())
                        n_frames = wf.getnframes()
                        segments_samples: list[np.ndarray] = []
                        for k in keeps:
                            s0 = max(0, min(n_frames, int(k.src_start * sr)))
                            s1 = max(s0, min(n_frames, int(k.src_end * sr)))
                            if s1 > s0:
                                wf.setpos(s0)
                                raw = wf.readframes(s1 - s0)
                                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                                if ch > 1:
                                    arr = arr.reshape(-1, ch).mean(axis=1)
                                segments_samples.append(arr)
                        if segments_samples:
                            raw_samples = np.concatenate(segments_samples)
                except Exception as exc:
                    logger.warning("Failed to compute WAV waveform for clip %s: %s", clip_id, exc)
            else:
                try:
                    ffmpeg_bin = detect_hardware(self.settings.hardware_profile).ffmpeg_path
                    src_media_path = verify_source_file(src)
                    segments_samples = []
                    for k in keeps:
                        dur_k = max(0.05, k.src_end - k.src_start)
                        proc = subprocess.run(
                            [
                                ffmpeg_bin,
                                "-hide_banner",
                                "-loglevel",
                                "error",
                                "-ss",
                                f"{k.src_start:.3f}",
                                "-t",
                                f"{dur_k:.3f}",
                                "-i",
                                str(src_media_path),
                                "-vn",
                                "-ac",
                                "1",
                                "-ar",
                                "8000",
                                "-f",
                                "s16le",
                                "pipe:1",
                            ],
                            capture_output=True,
                            timeout=10,
                        )
                        if proc.returncode == 0 and proc.stdout:
                            segments_samples.append(
                                np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
                            )
                    if segments_samples:
                        raw_samples = np.concatenate(segments_samples)
                except Exception as exc:
                    logger.warning("Failed to compute FFmpeg pipe waveform for clip %s: %s", clip_id, exc)

        peaks = [0.08] * eff_bins

        if raw_samples is not None and len(raw_samples):
            total_n = len(raw_samples)
            bin_raw = np.zeros(eff_bins, dtype=np.float32)
            for idx in range(eff_bins):
                a0 = int((idx / eff_bins) * total_n)
                a1 = max(a0 + 1, int(((idx + 1) / eff_bins) * total_n))
                sl = raw_samples[a0:min(total_n, a1)]
                if len(sl):
                    bin_raw[idx] = float(np.sqrt(np.mean(sl * sl)))
            max_val = float(np.max(bin_raw))
            if max_val > 1e-5:
                peaks = [round(min(1.0, float(v / max_val)), 4) for v in bin_raw]

        sfx_events = plan_sfx_events(
            duration_sec=out_dur,
            cut_times=[round(k.out_end, 3) for k in keeps[:-1]],
            beat_times=[],
            has_hook=bool(vis["hook_text"] and vis["hook_style"] != "none"),
            cfg=vis["sound"],
        )
        return {
            "clip_id": clip_id,
            "duration_sec": round(out_dur, 3),
            "bins": eff_bins,
            "peaks": peaks,
            "keeps": [
                {
                    "src_start": round(k.src_start, 3),
                    "src_end": round(k.src_end, 3),
                    "out_start": round(k.out_start, 3),
                    "out_end": round(k.out_end, 3),
                }
                for k in keeps
            ],
            "sfx_events": [
                {"kind": ev["name"], "time_sec": round(ev["t"], 3), "gain_db": ev["gain_db"]}
                for ev in sfx_events
            ],
            "sound_design": vis["sound"].to_dict(),
        }
