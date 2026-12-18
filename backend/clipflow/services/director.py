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

import numpy as np

from clipflow.core.effects import EffectsConfig, build_default_effects_for_style
from clipflow.core.sound_design import SoundDesignConfig, build_default_sound_for_style
from clipflow.db.models import Campaign, EditingTemplate, MomentCandidate


HIGH_AUTOMATION_CATEGORIES = {
    "podcast",
    "streamer_vod",
    "interview",
    "gaming",
    "youtube_longform",
    "storytelling",
    "cinema",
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
    if re.search(r"\b(?:scenepack|feature film|film montage|trailer|cinema|hollywood)\b", blob):
        return "cinema"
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


def build_concise_hook_suggestion(moment: MomentCandidate | None, fallback_title: str = "") -> str:
    """Create a grounded 3-6 word on-screen hook from verbatim transcript without fabricating quotes."""
    if moment is None:
        words = [w for w in re.split(r"\s+", fallback_title.strip()) if w]
        return " ".join(words[:6])
    raw = (moment.hook_line or moment.verbatim_transcript or fallback_title or "").strip()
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
    professional_dialogue: bool = False
    dialogue_accents: bool = False

    def clip_options(self) -> dict[str, Any]:
        """Persist the same automatic decisions for queued and direct production renders."""
        captions_off = self.subtitle_style == "none" or self.framing_mode == "source_aspect"
        style = {
            "subtitle_style": "minimalist" if captions_off else self.subtitle_style,
            "caption_mode": "none" if captions_off else (
                "single_word" if self.professional_dialogue or self.subtitle_style in {
                    "studio_podcast", "modern_podcast", "cinematic_editorial", "emotional_storytelling",
                    "luxury_editorial", "documentary", "minimalist", "kinetic_typography",
                    "streamer_reaction", "gaming",
                } else "auto"
            ),
            "speech_captions_enabled": not captions_off,
            "wide_framing_mode": self.wide_framing_mode,
            "punch_in_zoom": self.punch_in_zoom,
            "effects": self.effects.to_dict(),
            "sound_design": self.sound.to_dict(),
        }
        if self.professional_dialogue:
            style.update(
                professional_dialogue=True,
                dialogue_accents=self.dialogue_accents,
                wide_framing_mode="auto",
                subtitle_primary_color="#FAF5EB",
                subtitle_highlight_color="#FAF5EB",
                subtitle_font_size=90,
                font_family="Montserrat" if self.subtitle_style == "streamer_reaction" else "Inter",
                secondary_font_family="Playfair Display",
                font_weight=800,
                subtitle_animation="steady",
                vox_callouts_enabled=False,
                analytical_ledger_enabled=False,
            )
        return {
            "hook_text": self.hook_text,
            "hook_style": self.hook_style,
            "hook_duration_sec": self.hook_duration_sec,
            "crop_mode": self.framing_mode,
            "style_overrides": style,
        }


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

        start_s = float(moment.start_sec) if moment else 0.0
        end_s = float(moment.end_sec) if moment else min(12.0, dur)
        # Preservation changes clip timing, so require an explicit category here.
        is_promo = getattr(campaign, "content_category", None) == "promo"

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
        if cat == "cinema":
            style = "none"
            framing = "source_aspect"
            punch = False
            hook_style = "none"
            hook_dur = 0.0
            effects = EffectsConfig()
            notes.append("Cinema/trailer preservation: native framing, zero forced podcast captions or layout")
        elif is_promo:
            style = "minimalist"
            framing = "single_speaker"
            punch = False
            hook_style = "none"
            hook_dur = 0.0
            effects = EffectsConfig(preserve_original_edit=True)
            notes.append("Preservation mode active for the explicit promo campaign category")
        elif (m_cat == "gaming" and cat not in {"podcast", "interview", "storytelling"}) or cat == "gaming":
            style = "gaming"
            framing = "gaming_facecam_top"
            punch = crest_ratio >= 1.9
            hook_style = "animated_headline"
            hook_dur = 2.4
            effects = build_default_effects_for_style("gaming")
            notes.append("Gaming layout: HUD-safe captions + facecam/gameplay framing")
        elif (m_cat == "streamer_reaction" and cat not in {"podcast", "interview"}) or cat == "streamer_vod":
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
        professional_dialogue = (
            template is None and not eff_final.preserve_original_edit
            and style not in {"gaming", "none"} and cat != "cinema"
            and (moment is not None or cat in {"podcast", "interview", "streamer_vod", "storytelling"})
        )
        if professional_dialogue:
            if cat == "interview" and style == "studio_podcast" and 0 < wps < 2.5:
                style = "cinematic_editorial"
            framing = "auto_podcast_director"
            punch = False
            hook_style, hook_dur = "none", 0.0
            eff_final = eff_final.zeroed()
            notes.append("Preserve source camera cuts and dialogue pauses; use measured participant framing")
        dialogue_accents = professional_dialogue and overlay_allowed and (
            cat == "streamer_vod" or m_cat == "streamer_reaction"
        ) and (
            not campaign or (campaign.music_policy or "").strip().lower() != "original_only"
        )
        if dialogue_accents:
            sound_default = SoundDesignConfig(sound_design_enabled=True, structural_sfx_only=True)
        elif professional_dialogue or cat in {"podcast", "interview"}:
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
            professional_dialogue=professional_dialogue,
            dialogue_accents=dialogue_accents and sound_final.sound_design_enabled,
        )

    def plan_cut_refinements(
        self,
        qc_report: dict[str, Any],
        *,
        trim_start: float,
        trim_end: float,
        words: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Translate rendered cut-boundary QC diagnostics into deterministic planner refinements."""
        new_start = float(trim_start)
        new_end = float(trim_end)
        notes: list[str] = []
        style_patches: dict[str, Any] = {}
        issues = qc_report.get("issues") or []
        src_words = words or []

        for issue in issues:
            code = str(issue.get("code") or "")
            t_sec = issue.get("time_sec")
            if code == "abrupt_trim_start" and src_words:
                for w in src_words:
                    ws, we = float(w.get("start", 0.0)), float(w.get("end", 0.0))
                    if (ws + 0.05) < new_start < (we - 0.05):
                        new_start = max(0.0, round(ws - 0.06, 3))
                        notes.append(f"Shifted trim_start to clean pre-word breath ({new_start:.2f}s).")
                        break
            elif code == "abrupt_trim_end" and src_words:
                for w in src_words:
                    ws, we = float(w.get("start", 0.0)), float(w.get("end", 0.0))
                    if (ws + 0.05) < new_end < (we - 0.05):
                        new_end = round(we + 0.12, 3)
                        notes.append(f"Extended trim_end past trailing word '{w.get('word', '')}' ({new_end:.2f}s).")
                        break
            elif code == "weak_opening_audio" and src_words:
                first_w = next((w for w in src_words if float(w.get("start", 0.0)) >= new_start + 0.5), None)
                if first_w and float(first_w["start"]) - new_start > 1.2:
                    new_start = round(float(first_w["start"]) - 0.18, 3)
                    notes.append(f"Tightened silent opening lead to {new_start:.2f}s.")
            elif code == "low_caption_contrast":
                style_patches["caption_auto_contrast"] = True
                notes.append("Enabled automatic caption contrast enhancement.")
            elif code == "face_caption_overlap":
                style_patches["subtitle_position_y_pct"] = 0.81
                notes.append("Lowered caption lane to 81% to clear detected face.")
            elif code == "cut_audio_step" and t_sec is not None:
                style_patches["boundary_audio_fade_sec"] = 0.035
                notes.append(f"Requested 35ms boundary crossfade near {float(t_sec):.2f}s.")

        return {
            "trim_start_sec": new_start,
            "trim_end_sec": new_end,
            "style_patches": style_patches,
            "applied_notes": notes,
        }
