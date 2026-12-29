"""Content-aware Editing Director and campaign rule arbitration.

Selects coherent subtitle typography, cinematic effects, framing mode,
and opening hook styling based on content category, speech delivery, audio
reactions, scene pacing, source visual characteristics (preserving already
edited promotional footage), and mandatory campaign restrictions.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from clipflow.core.effects import EffectsConfig, build_default_effects_for_style
from clipflow.core.portrait_reframe import detect_letterbox_bounds
from clipflow.core.sound_design import SoundDesignConfig, build_default_sound_for_style
from clipflow.db.models import Campaign, EditingTemplate, MomentCandidate


HIGH_AUTOMATION_CATEGORIES = {
    "podcast",
    "streamer_vod",
    "interview",
    "gaming",
    "youtube_longform",
    "storytelling",
}


def infer_content_category(
    title: str = "",
    brand_name: str = "",
    rules: str = "",
    explicit: str | None = None,
) -> str:
    """Infer primary long-form clipping specialty category from metadata."""
    val = (explicit or "").strip().lower()
    if val in HIGH_AUTOMATION_CATEGORIES:
        return val
    blob = f"{title} {brand_name} {rules}".lower()
    if any(k in blob for k in ("gaming", "valorant", "bgmi", "fortnite", "minecraft", "gta", "esports", "gameplay", "clutch")):
        return "gaming"
    if any(k in blob for k in ("twitch", "kick", "stream", "vod", "livestream", "streamer", "reaction")):
        return "streamer_vod"
    if any(k in blob for k in ("interview", "q&a", "firechat", "roundtable")):
        return "interview"
    if any(k in blob for k in ("podcast", "joe rogan", "trs", "talk show", "host", "guest")):
        return "podcast"
    if any(k in blob for k in ("story", "documentary", "cinema", "emotional", "film", "essay")):
        return "storytelling"
    if any(k in blob for k in ("youtube", "creator", "vlog", "deep dive", "long-form", "longform")):
        return "youtube_longform"
    return "general"


def detect_multispeaker_conversation(
    source_path: Path | None,
    *,
    start_sec: float = 0.0,
    end_sec: float = 30.0,
    max_samples: int = 8,
) -> bool:
    """Detect whether a landscape video window features multiple people conversing simultaneously."""
    if source_path is None or not source_path.is_file():
        return False
    haar_xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
    if not haar_xml.exists():
        haar_xml = Path(cv2.__file__).parent / "data" / "haarcascade_frontalface_default.xml"
    prof_xml = Path(cv2.data.haarcascades) / "haarcascade_profileface.xml"
    if not prof_xml.exists():
        prof_xml = Path(cv2.__file__).parent / "data" / "haarcascade_profileface.xml"
    haar = cv2.CascadeClassifier(str(haar_xml)) if haar_xml.exists() else None
    prof = cv2.CascadeClassifier(str(prof_xml)) if prof_xml.exists() else None
    if (haar is None or haar.empty()) and (prof is None or prof.empty()):
        return False

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        return False
    try:
        dur = max(1.0, float(end_sec) - float(start_sec))
        pad = min(1.0, dur * 0.08)
        sample_ts = np.linspace(float(start_sec) + pad, max(float(start_sec) + pad, float(end_sec) - pad), max_samples)
        multi_frames = 0
        for ts in sample_ts:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(ts)) * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None or frame.ndim != 3:
                continue
            h, w = frame.shape[:2]
            if w <= int(h * 1.2) or min(h, w) < 120:
                continue
            hw = min(w, 800)
            hh = max(2, int(round(h * hw / max(1, w))))
            gray = cv2.cvtColor(cv2.resize(frame, (hw, hh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            min_sz = max(24, hw // 28)
            detections: list[tuple[int, int, int, int]] = []
            if haar is not None and not haar.empty():
                detections.extend(haar.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)))
            if prof is not None and not prof.empty():
                detections.extend(prof.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)))
                for (fx, fy, fbw, fbh) in prof.detectMultiScale(cv2.flip(gray, 1), scaleFactor=1.08, minNeighbors=5, minSize=(min_sz, min_sz)):
                    detections.append((hw - fx - fbw, fy, fbw, fbh))
            boxes: list[tuple[float, float]] = []
            for (fx, fy, fbw, fbh) in detections:
                cx = (fx + fbw * 0.5) / max(1, hw)
                cy = (fy + fbh * 0.5) / max(1, hh)
                fw_n = fbw / max(1, hw)
                fh_n = fbh / max(1, hh)
                if cy <= 0.72 and fh_n >= 0.075 and (fw_n * fh_n) >= 0.005:
                    if all(abs(cx - ox) > 0.14 for ox, _ in boxes):
                        boxes.append((float(cx), float(fh_n)))
            if len(boxes) >= 2 and (max(b[0] for b in boxes) - min(b[0] for b in boxes)) >= 0.20:
                multi_frames += 1
                if multi_frames >= 2:
                    return True
        return False
    finally:
        cap.release()


def detect_already_edited_promo(
    source_path: Path | None,
    *,
    start_sec: float = 0.0,
    end_sec: float = 10.0,
    scene_cuts: list[float] | None = None,
) -> tuple[bool, str]:
    """Heuristically detect already professionally edited promotional footage.

    Looks for rapid commercial cut cadence alongside glossy letterbox bars or
    high contrast/vignette grading so we preserve existing composition and audio.
    """
    cuts_in_window = [
        float(c) for c in (scene_cuts or []) if start_sec <= float(c) <= end_sec
    ]
    dur = max(1.0, end_sec - start_sec)
    cuts_per_10s = (len(cuts_in_window) / dur) * 10.0
    if cuts_per_10s >= 6.5:
        return True, f"High commercial cut cadence ({cuts_per_10s:.1f} cuts/10s) detected"
    if cuts_per_10s >= 4.2 and len(cuts_in_window) >= 4:
        # Rapid 2-camera podcast banter holds individual shots >3.2s; true sizzle/promo montages stay tight.
        boundaries = [float(start_sec)] + sorted(cuts_in_window) + [float(end_sec)]
        shot_durs = [b - a for a, b in zip(boundaries, boundaries[1:]) if b > a]
        if shot_durs and max(shot_durs) <= 3.2:
            return True, f"High commercial cut cadence ({cuts_per_10s:.1f} cuts/10s) detected"

    if source_path is None or not source_path.exists() or cuts_per_10s < 2.6:
        return False, ""

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        return False, ""
    try:
        pad = min(1.0, dur * 0.1)
        sample_ts = np.linspace(start_sec + pad, max(start_sec + pad, end_sec - pad), 6)
        sampled_frames: list[np.ndarray] = []
        for ts in sample_ts:
            cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(ts)) * 1000.0)
            ok, frame = cap.read()
            if ok and frame is not None and min(frame.shape[:2]) >= 120:
                sampled_frames.append(frame)
        # Require consistent deep cinema letterbox bars (>= 8.5% per side) across sampled frames
        # so 2-camera widescreen interviews with subtle 7% framing mattes are not misclassified.
        lb = detect_letterbox_bounds(sampled_frames, min_bar_frac=0.085)
        if lb is not None and (lb[0] + (1.0 - lb[1])) >= 0.18:
            return True, "Cinema letterbox + multi-cut editorial grading detected"
        return False, ""
    finally:
        cap.release()


_FILLER_OPENING_RE = re.compile(
    r"^(?:so(?:\s+then)?|and(?:\s+then)?|but|then|well|yeah|yep|nah|like|you\s+know|i\s+mean|dude|bro|man|um+|uh+)\b[\s,]*",
    re.IGNORECASE,
)


def is_truncated_filler_hook(text: str, *, max_words: int = 6) -> bool:
    """Return True when slicing <=max_words from a long run-on or filler-led sentence creates a broken fragment."""
    first_sentence = re.split(r"[.!?。！？।]+(?=\s|$)", text.strip(), maxsplit=1)[0]
    clause = first_sentence.strip(" ,:;-\"'")
    words = [w for w in clause.split() if w]
    if len(words) <= max_words:
        return False
    if _FILLER_OPENING_RE.match(clause):
        return True
    return len(words) >= 16


def build_concise_hook_suggestion(moment: MomentCandidate | None, fallback_title: str = "") -> str:
    """Create a grounded 3-6 word on-screen hook from verbatim transcript without fabricating quotes."""
    if moment is None:
        words = [w for w in re.split(r"\s+", fallback_title.strip()) if w]
        return " ".join(words[:6])
    raw = (moment.hook_line or moment.verbatim_transcript or fallback_title or "").strip()
    if getattr(moment, "analysis_method", None) == "local_heuristic":
        spoken = (moment.verbatim_transcript or raw).strip()
        if is_truncated_filler_hook(spoken, max_words=6):
            return ""
    # Keep first sentence or clause so on-screen opening hook stays punchy and accurate
    first_clause = re.split(r"[.!?\n।]+", raw, maxsplit=1)[0].strip(" ,:;-\"'")
    words = [w for w in first_clause.split() if w]
    if not words:
        words = [w for w in raw.split() if w]
    return " ".join(words[:6])


@dataclass
class DirectorDecision:
    """Concrete styling & framing plan emitted by the Editing Director."""

    subtitle_style: str
    framing_mode: str
    punch_in_zoom: bool
    effects: EffectsConfig
    hook_text: str
    hook_style: str
    hook_duration_sec: float
    preserve_original_edit: bool
    allow_broll: bool
    overlay_allowed: bool
    sound: SoundDesignConfig
    director_notes: list[str]
    campaign_overrides: list[str]
    wide_framing_mode: str = "auto"


class EditingDirector:
    """Chooses editorial direction and strictly enforces campaign compliance boundaries."""

    def apply_campaign_guardrails(
        self,
        campaign: Campaign | None,
        effects: EffectsConfig,
        *,
        allow_broll: bool = False,
        overlay_allowed: bool = True,
        punch_in_zoom: bool = False,
    ) -> tuple[EffectsConfig, bool, bool, bool, list[str]]:
        """Enforce campaign restrictions so aesthetics never violate campaign rules."""
        overrides: list[str] = []
        eff = EffectsConfig.from_dict(effects.to_dict())
        out_broll = allow_broll
        out_overlay = overlay_allowed
        out_punch = punch_in_zoom

        if campaign is None:
            return eff, out_broll, out_overlay, out_punch, overrides

        rules_blob = f"{campaign.footage_rules or ''} {campaign.editing_rules or ''}".lower()

        if any(
            phrase in rules_blob
            for phrase in ("no outside footage", "no external footage", "no b-roll", "no broll", "no stock footage")
        ):
            if out_broll:
                out_broll = False
                overrides.append("Disabled B-roll (prohibited by campaign footage rules)")

        if not bool(campaign.overlay_logo_allowed):
            if out_overlay:
                out_overlay = False
                overrides.append("Disabled overlay/logo badges (overlay_logo_allowed=False)")

        if any(
            phrase in rules_blob
            for phrase in (
                "no effects",
                "no visual effects",
                "no filters",
                "no color grading",
                "preserve original",
                "minimal edits only",
                "unmodified",
                "no overlays",
            )
        ):
            eff = eff.zeroed(preserve=True)
            out_punch = False
            out_broll = False
            overrides.append("Preserved clean footage: disabled grading/grain/burns/zooms per campaign editing rules")
        else:
            if any(k in rules_blob for k in ("no film burn", "no flashing", "no light leak", "no grain")):
                eff.film_burn_intensity = 0.0
                eff.light_leak_intensity = 0.0
                eff.film_grain_intensity = 0.0
                eff.film_grain_style = "none"
                overrides.append("Disabled burns/light leaks/grain per campaign rule")
            if any(k in rules_blob for k in ("no lut", "no color change", "original color")):
                eff.color_grade_preset = "none"
                eff.color_lut_path = None
                overrides.append("Disabled color LUT/grading per campaign rule")

        return eff, out_broll, out_overlay, out_punch, overrides

    def apply_sound_guardrails(
        self,
        campaign: Campaign | None,
        sound: SoundDesignConfig,
        *,
        preserve_original_edit: bool = False,
    ) -> tuple[SoundDesignConfig, list[str]]:
        """Enforce campaign audio rules (music_policy, editing_rules) without altering dialogue sync."""
        overrides: list[str] = []
        snd = SoundDesignConfig.from_dict(sound.to_dict())
        if preserve_original_edit:
            snd.sound_design_enabled = False
            snd.background_music_path = None
            snd.ambient_bed_intensity = 0.0
            snd.ambient_bed_windows = []
            snd.structural_sfx_events = []
            overrides.append("Preserved original source audio (disabled added SFX/music)")
            return snd, overrides

        if campaign is None:
            return snd, overrides

        rules_blob = f"{campaign.footage_rules or ''} {campaign.editing_rules or ''}".lower()
        music_policy = (campaign.music_policy or "").strip().lower()
        if music_policy == "original_only" or any(
            k in rules_blob for k in ("no background music", "no music", "original audio only", "no external audio")
        ):
            if snd.background_music_path:
                snd.background_music_path = None
                overrides.append("Disabled added background music (campaign requires original audio only)")
        if any(
            k in rules_blob
            for k in (
                "no sound effects",
                "no sfx",
                "no added music or sound effects",
                "no added sound effects",
                "original audio only",
                "no effects",
                "unmodified",
            )
        ):
            if snd.sound_design_enabled or snd.ambient_bed_intensity > 0.0 or snd.ambient_bed_windows:
                snd.sound_design_enabled = False
                snd.ambient_bed_intensity = 0.0
                snd.ambient_bed_windows = []
                snd.structural_sfx_events = []
                overrides.append("Disabled added SFX/ambient bed per campaign editing rules")
        return snd, overrides

    def direct_clip(
        self,
        *,
        campaign: Campaign | None,
        moment: MomentCandidate | None,
        template: EditingTemplate | None = None,
        source_path: Path | None = None,
        energy_bins: list[float] | None = None,
        fallback_title: str = "",
        source_title: str = "",
    ) -> DirectorDecision:
        """Pick context-aware look & pacing while keeping campaign rules supreme."""
        notes: list[str] = []
        cat = infer_content_category(
            campaign.title if campaign else "",
            campaign.brand_name if campaign else "",
            f"{campaign.footage_rules if campaign else ''} {campaign.editing_rules if campaign else ''}",
            getattr(campaign, "content_category", None) if campaign else None,
        )
        m_cat = (moment.category if moment else "").lower()
        transcript = (moment.verbatim_transcript if moment else "") or ""
        dur = float(moment.duration_sec if moment else 30.0)
        wps = len(transcript.split()) / max(1.0, dur)

        scene_cuts: list[float] = []
        if moment and moment.scene_boundaries_json:
            try:
                scene_cuts = [float(x) for x in json.loads(moment.scene_boundaries_json)]
            except Exception:
                scene_cuts = []

        start_s = float(moment.start_sec) if moment else 0.0
        end_s = float(moment.end_sec) if moment else min(12.0, dur)
        is_promo, promo_reason = detect_already_edited_promo(
            source_path, start_sec=start_s, end_sec=end_s, scene_cuts=scene_cuts
        )
        if cat == "general" and not is_promo:
            src_cat = infer_content_category(source_title or (source_path.stem if source_path else ""))
            if src_cat in {"podcast", "interview"}:
                cat = src_cat
            elif detect_multispeaker_conversation(source_path, start_sec=start_s, end_sec=end_s):
                cat = "podcast"
                notes.append("Visual multi-speaker framing detected: using studio podcast direction")

        # Compute vocal excitement / reaction spike ratio
        crest_ratio = 1.0
        if energy_bins and moment is not None:
            b0 = max(0, int(start_s / 0.5))
            b1 = min(len(energy_bins), max(b0 + 1, int(end_s / 0.5)))
            sl = [float(x) for x in energy_bins[b0:b1]]
            if sl:
                med = float(np.median(sl)) or 0.05
                crest_ratio = max(sl) / max(0.05, med)

        # Select signature aesthetic matching content intent
        if is_promo:
            style = "minimalist"
            framing = "single_speaker"
            punch = False
            hook_style = "none"
            hook_dur = 0.0
            effects = EffectsConfig(preserve_original_edit=True)
            notes.append(f"Preservation mode active: {promo_reason}")
        elif (m_cat == "gaming" and cat not in {"podcast", "interview", "storytelling"}) or cat == "gaming":
            style = "gaming"
            framing = "gaming_facecam_top"
            punch = crest_ratio >= 1.9
            hook_style = "animated_headline"
            hook_dur = 2.4
            effects = build_default_effects_for_style("gaming")
            notes.append("Gaming layout: HUD-safe captions + facecam/gameplay framing")
        elif (m_cat == "streamer_reaction" and cat not in {"podcast", "interview"}) or cat == "streamer_vod" or (crest_ratio >= 2.2 and cat not in {"podcast", "interview"}):
            style = "streamer_reaction"
            framing = "single_speaker"
            punch = True
            hook_style = "animated_headline"
            hook_dur = 2.2
            effects = build_default_effects_for_style("streamer_reaction")
            notes.append(f"Reaction-driven streamer pacing (crest={crest_ratio:.1f}x, wps={wps:.1f})")
        elif m_cat in {"emotional", "story"} or cat == "storytelling":
            if "luxury" in (campaign.title.lower() if campaign else ""):
                style = "luxury_editorial"
            elif m_cat == "emotional":
                style = "emotional_storytelling"
            else:
                style = "cinematic_editorial"
            framing = "auto_podcast_director" if cat in {"podcast", "interview"} else "single_speaker"
            punch = wps >= 2.8
            hook_style = "title_card" if m_cat == "story" else "animated_headline"
            hook_dur = 2.8
            effects = build_default_effects_for_style(style)
            effects.fade_transition_sec = 0.0
            notes.append(f"Storytelling/emotional direction ({style}) with restrained film texture")
        elif cat == "interview" and "split" in ((template.framing_mode if template else "") + (campaign.title if campaign else "")).lower():
            style = "modern_podcast"
            framing = "split_screen"
            punch = False
            hook_style = "animated_headline"
            hook_dur = 2.5
            effects = build_default_effects_for_style("modern_podcast")
            notes.append("Interview split framing with clean podcast hierarchy")
        elif cat in {"podcast", "interview", "youtube_longform"}:
            # Business/executive tone vs documentary restraint vs flagship Studio Podcast
            title_blob = (campaign.title if campaign else "").lower()
            tpl_style = template.subtitle_style if template else None
            if any(w in title_blob for w in ("business", "founder", "finance", "saas", "b2b")):
                style = "modern_podcast"
                effects = EffectsConfig(color_grade_preset="clean_commercial")
                punch = False
                framing = template.framing_mode if (template and template.framing_mode) else "single_speaker"
                hook_style = "animated_headline"
                hook_dur = 2.5
                notes.append("Business podcast aesthetic: clean sans typography, zero clutter")
            elif any(w in title_blob for w in ("doc", "journal", "case study", "history")):
                style = "documentary"
                effects = build_default_effects_for_style("documentary")
                punch = False
                framing = template.framing_mode if (template and template.framing_mode) else "single_speaker"
                hook_style = "animated_headline"
                hook_dur = 2.5
                notes.append("Documentary restraint: subtle grain, balanced pacing")
            elif tpl_style and tpl_style not in {"modern_podcast", "studio_podcast"}:
                style = tpl_style
                effects = (
                    EffectsConfig.from_dict(json.loads(template.effects_json or "{}"))
                    if getattr(template, "effects_json", None)
                    else build_default_effects_for_style(style)
                )
                punch = bool(template.punch_in_zoom) if template else False
                framing = template.framing_mode if (template and template.framing_mode) else "auto_podcast_director"
                hook_style = getattr(template, "hook_style_default", "animated_headline")
                hook_dur = float(getattr(template, "hook_duration_default_sec", 2.5))
                notes.append(f"Respecting selected podcast template ({template.name})")
            else:
                style = "studio_podcast"
                effects = EffectsConfig()
                punch = False
                framing = (
                    template.framing_mode
                    if (template and template.framing_mode and template.framing_mode not in {"auto_active_speaker", "single_speaker"})
                    else "auto_podcast_director"
                )
                hook_style = "none"
                hook_dur = 0.0
                notes.append("Studio Podcast flagship direction: speaker-led portrait, single-word timing & grounded graphics")
        else:
            style = template.subtitle_style if (template and template.subtitle_style) else "modern_podcast"
            framing = template.framing_mode if (template and template.framing_mode) else "single_speaker"
            punch = bool(template.punch_in_zoom) if template else False
            effects = (
                EffectsConfig.from_dict(json.loads(template.effects_json or "{}"))
                if (template and getattr(template, "effects_json", None))
                else build_default_effects_for_style(style)
            )
            hook_style = getattr(template, "hook_style_default", "animated_headline") if template else "animated_headline"
            hook_dur = float(getattr(template, "hook_duration_default_sec", 2.5) if template else 2.5)
            notes.append(f"Applied template baseline ({style})")

        if cat in {"podcast", "interview"}:
            # Anti-cliché R3 rule: suppress unmotivated film burns, light leaks, and fade transitions on podcast/interview cuts
            effects.film_burn_intensity = 0.0
            effects.light_leak_intensity = 0.0
            effects.fade_transition_sec = 0.0

        allow_broll = bool(getattr(template, "broll_enabled", False))
        overlay_allowed = bool(campaign.overlay_logo_allowed) if campaign else True

        eff_final, allow_broll, overlay_allowed, punch, overrides = self.apply_campaign_guardrails(
            campaign,
            effects,
            allow_broll=allow_broll,
            overlay_allowed=overlay_allowed,
            punch_in_zoom=punch,
        )
        if cat in {"podcast", "interview"}:
            sound_default = SoundDesignConfig(sound_design_enabled=False, dialogue_enhance=True)
        else:
            sound_default = build_default_sound_for_style(style)
        sound_final, snd_overrides = self.apply_sound_guardrails(
            campaign,
            sound_default,
            preserve_original_edit=eff_final.preserve_original_edit,
        )
        overrides.extend(snd_overrides)

        if style in {"studio_podcast", "modern_podcast"}:
            wide_framing_mode = "dual_stack"
        elif style in {"cinematic_editorial", "documentary", "vox_editorial", "emotional_storytelling", "luxury_editorial"}:
            wide_framing_mode = "editorial_stage"
        elif style == "kinetic_typography":
            wide_framing_mode = "kinetic_rack"
        else:
            wide_framing_mode = "auto"

        hook_text = "" if hook_style == "none" else build_concise_hook_suggestion(moment, fallback_title)
        if not hook_text:
            hook_style = "none"
        return DirectorDecision(
            subtitle_style=style,
            framing_mode=framing,
            punch_in_zoom=punch,
            effects=eff_final,
            hook_text=hook_text,
            hook_style=hook_style,
            hook_duration_sec=hook_dur if hook_text else 0.0,
            preserve_original_edit=eff_final.preserve_original_edit,
            allow_broll=allow_broll,
            overlay_allowed=overlay_allowed,
            sound=sound_final,
            director_notes=notes,
            campaign_overrides=overrides,
            wide_framing_mode=wide_framing_mode,
        )
