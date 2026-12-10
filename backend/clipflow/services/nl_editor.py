"""Validated Natural-Language Editing Assistant (Phase 8).

Translates natural-language video editing instructions into strict, inspectable
timeline & style mutations backed by the existing non-destructive Clip model and
campaign guardrails. Paid API usage is disabled unless explicitly opted in.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

from sqlalchemy import select

from clipflow.config import Settings
from clipflow.core.effects import EffectsConfig, build_default_effects_for_style
from clipflow.core.sound_design import SoundDesignConfig
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, Clip, EditingTemplate, TranscriptSegment
from clipflow.services.director import EditingDirector
from clipflow.services.editor import EditorService


SUPPORTED_NL_EXAMPLES = [
    "Make the subtitles more cinematic",
    "Add a film burn before the punchline",
    "Remove the first 3 seconds",
    "Make the captions smaller / larger",
    "Use elegant serif typography",
    "Reduce the zooms",
    "Keep both podcast speakers visible",
    "Make this look like a professional Instagram edit",
    "Set opening hook to <headline>",
    "Remove opening hook",
    "Move captions to 72%",
    "Add subtle sound effects",
]

_WORD_NUMBERS = {
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
}


def _parse_seconds_token(tok: str) -> float | None:
    clean = tok.strip().lower()
    if clean in _WORD_NUMBERS:
        return _WORD_NUMBERS[clean]
    try:
        val = float(clean)
        return val if val > 0 else None
    except ValueError:
        return None


def _clean_style_overrides(style_ov: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(style_ov, dict):
        return {}
    return {k: copy.deepcopy(v) for k, v in style_ov.items() if k != "_history"}


class NaturalLanguageEditorService:
    """Translates validated natural-language commands into previewable, undoable edits."""

    def __init__(self, db: DatabaseManager, settings: Settings, review_service) -> None:
        self.db = db
        self.settings = settings
        self.review = review_service

    def interpret_and_optionally_apply(
        self,
        clip_id: int,
        instruction: str,
        *,
        apply: bool = False,
    ) -> dict[str, Any]:
        raw_inst = (instruction or "").strip()
        if not raw_inst:
            return {
                "clip_id": clip_id,
                "supported": False,
                "applied": False,
                "summary": "Enter an editing instruction.",
                "warnings": [],
                "changes": {},
                "examples": SUPPORTED_NL_EXAMPLES,
                "clip": None,
            }

        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            tpl = session.get(EditingTemplate, clip.template_id) if clip.template_id else None
            segments = list(
                session.scalars(
                    select(TranscriptSegment)
                    .where(
                        TranscriptSegment.source_id == clip.source_id,
                        TranscriptSegment.end_sec >= clip.trim_start_sec,
                        TranscriptSegment.start_sec <= clip.trim_end_sec,
                    )
                    .order_by(TranscriptSegment.segment_index.asc())
                ).all()
            )
            words = [w for s in segments for w in json.loads(s.words_json or "[]")]
            cur_start = float(clip.trim_start_sec)
            cur_end = float(clip.trim_end_sec)
            cur_dur = max(0.5, cur_end - cur_start)
            style_ov = _clean_style_overrides(json.loads(getattr(clip, "style_overrides_json", "") or "null"))
            eff_style = str(style_ov.get("subtitle_style") or (tpl.subtitle_style if tpl else "modern_podcast"))
            cur_font_size = int(style_ov.get("subtitle_font_size") or (tpl.subtitle_font_size if tpl else 56))
            cur_effects = dict(style_ov.get("effects") or {})
            cur_sound = dict(style_ov.get("sound_design") or {})
            hook_style = str(getattr(clip, "hook_style", "animated_headline") or "animated_headline")

        low = raw_inst.lower()
        updates: dict[str, Any] = {}
        next_style_ov = copy.deepcopy(style_ov)
        descriptions: list[str] = []
        warnings: list[str] = []

        # 1. Exact Hook Commands
        hook_match = re.match(r"^(?:set|change|make)\s+(?:opening\s+)?hook\s+(?:text\s+)?to\s+(.+)$", raw_inst, flags=re.I)
        if hook_match:
            new_hook = hook_match.group(1).strip().strip('"\'')
            updates["hook_text"] = new_hook
            if hook_style == "none":
                updates["hook_style"] = "animated_headline"
            descriptions.append(f"Set opening hook text to '{new_hook}'")
        elif re.search(r"\b(remove|hide|clear|disable)\b.*\bhook\b", low):
            updates["hook_text"] = ""
            updates["hook_style"] = "none"
            descriptions.append("Removed opening hook overlay")

        # 2. Trim / Duration Commands
        m_first = re.search(
            r"(?:remove|cut|trim)\s+(?:the\s+)?first\s+([0-9]+(?:\.[0-9]+)?|one|two|three|four|five|six|seven|eight|nine|ten)\s+seconds?",
            low,
        )
        m_last = re.search(
            r"(?:remove|cut|trim)\s+(?:the\s+)?last\s+([0-9]+(?:\.[0-9]+)?|one|two|three|four|five|six|seven|eight|nine|ten)\s+seconds?",
            low,
        )
        m_keep = re.search(
            r"keep\s+([0-9]+(?:\.[0-9]+)?)\s*(?:to|-)\s*([0-9]+(?:\.[0-9]+)?)\s*seconds?",
            low,
        )
        if m_first:
            sec = _parse_seconds_token(m_first.group(1))
            if sec and cur_end - (cur_start + sec) >= 1.5:
                updates["trim_start_sec"] = round(cur_start + sec, 3)
                descriptions.append(f"Trimmed first {sec:.1f}s (new start {updates['trim_start_sec']:.2f}s)")
            else:
                return {
                    "clip_id": clip_id,
                    "supported": False,
                    "applied": False,
                    "summary": f"Cannot remove first {m_first.group(1)}s: remaining clip would be shorter than 1.5s.",
                    "warnings": [],
                    "changes": {},
                    "examples": SUPPORTED_NL_EXAMPLES,
                    "clip": None,
                }
        elif m_last:
            sec = _parse_seconds_token(m_last.group(1))
            if sec and (cur_end - sec) - cur_start >= 1.5:
                updates["trim_end_sec"] = round(cur_end - sec, 3)
                descriptions.append(f"Trimmed last {sec:.1f}s (new end {updates['trim_end_sec']:.2f}s)")
            else:
                return {
                    "clip_id": clip_id,
                    "supported": False,
                    "applied": False,
                    "summary": f"Cannot remove last {m_last.group(1)}s: remaining clip would be shorter than 1.5s.",
                    "warnings": [],
                    "changes": {},
                    "examples": SUPPORTED_NL_EXAMPLES,
                    "clip": None,
                }
        elif m_keep:
            k0, k1 = float(m_keep.group(1)), float(m_keep.group(2))
            if 0.0 <= k0 < k1 <= cur_dur + 0.05 and (k1 - k0) >= 1.2:
                updates["trim_start_sec"] = round(cur_start + k0, 3)
                updates["trim_end_sec"] = round(min(cur_end, cur_start + k1), 3)
                descriptions.append(f"Adjusted clip range to {k0:.1f}s-{k1:.1f}s")
            else:
                return {
                    "clip_id": clip_id,
                    "supported": False,
                    "applied": False,
                    "summary": f"Keep range {k0:.1f}s-{k1:.1f}s is outside clip duration ({cur_dur:.1f}s).",
                    "warnings": [],
                    "changes": {},
                    "examples": SUPPORTED_NL_EXAMPLES,
                    "clip": None,
                }

        # 3. Framing / Multi-Speaker Split Screen
        if any(
            k in low
            for k in (
                "both speakers",
                "both podcast speakers",
                "keep both",
                "split screen",
                "two speakers",
                "dual speaker",
            )
        ):
            updates["crop_mode"] = "split_screen"
            descriptions.append("Switched layout to dual-speaker split screen")
        elif any(k in low for k in ("single speaker", "active speaker", "focus on speaker")):
            updates["crop_mode"] = "active_speaker"
            descriptions.append("Switched layout to active-speaker tracking")

        # 4. Aesthetic / Style Commands
        if any(k in low for k in ("instagram edit", "reels edit", "professional instagram")):
            next_style_ov["subtitle_style"] = "modern_podcast"
            next_style_ov["font_family"] = "Inter"
            next_style_ov["secondary_font_family"] = "Playfair Display"
            updates["platform_target"] = "instagram_reels"
            eff = build_default_effects_for_style("modern_podcast").to_dict()
            eff["color_grade_preset"] = "warm_film"
            eff["vignette_strength"] = max(0.18, float(eff.get("vignette_strength", 0.0)))
            next_style_ov["effects"] = {**cur_effects, **eff}
            descriptions.append("Applied Instagram Reels polish (Modern Podcast typography, Reels safe zones, subtle grade)")
        elif any(k in low for k in ("more cinematic", "cinematic style", "cinematic subtitle", "premiere look", "after effects")):
            next_style_ov["subtitle_style"] = "cinematic_editorial"
            next_style_ov["font_family"] = "Inter"
            next_style_ov["secondary_font_family"] = "Cormorant Garamond"
            next_style_ov["subtitle_font_size"] = 56
            eff = build_default_effects_for_style("cinematic_editorial").to_dict()
            next_style_ov["effects"] = {**cur_effects, **eff}
            descriptions.append("Upgraded subtitles & atmosphere to Cinematic Editorial (mixed sans + Cormorant serif + 35mm grain)")
        elif "luxury" in low:
            next_style_ov["subtitle_style"] = "luxury_editorial"
            next_style_ov["font_family"] = "Montserrat"
            next_style_ov["secondary_font_family"] = "Playfair Display"
            descriptions.append("Switched preset to Luxury Editorial")
        elif "vintage" in low or "retro film" in low:
            next_style_ov["subtitle_style"] = "vintage_film"
            eff = build_default_effects_for_style("vintage_film").to_dict()
            next_style_ov["effects"] = {**cur_effects, **eff}
            descriptions.append("Switched preset to Vintage Film with warm grain")
        elif "documentary" in low:
            next_style_ov["subtitle_style"] = "documentary"
            next_style_ov["font_family"] = "DM Sans"
            descriptions.append("Switched preset to restrained Documentary typography")
        elif "minimalist" in low or "minimal subtitle" in low:
            next_style_ov["subtitle_style"] = "minimalist"
            descriptions.append("Switched preset to Minimalist captions")

        # 5. Typography Sizing, Fonts, Placement
        if any(k in low for k in ("elegant serif", "use serif", "serif typography", "serif font")):
            next_style_ov["font_family"] = "Cormorant Garamond"
            next_style_ov["secondary_font_family"] = "Playfair Display"
            if eff_style == "modern_podcast" and "subtitle_style" not in next_style_ov:
                next_style_ov["subtitle_style"] = "cinematic_editorial"
            descriptions.append("Applied Cormorant Garamond & Playfair Display serif typography")
        elif any(k in low for k in ("clean sans", "modern font", "inter font", "sans-serif")):
            next_style_ov["font_family"] = "Inter"
            descriptions.append("Applied crisp Inter sans-serif primary font")

        if any(k in low for k in ("smaller caption", "captions smaller", "smaller subtitle", "subtitles smaller", "reduce caption size")):
            new_sz = max(34, cur_font_size - 8)
            next_style_ov["subtitle_font_size"] = new_sz
            descriptions.append(f"Reduced subtitle size from {cur_font_size}px to {new_sz}px")
        elif any(k in low for k in ("larger caption", "captions larger", "bigger caption", "captions bigger", "bigger subtitle", "increase caption size")):
            new_sz = min(84, cur_font_size + 8)
            next_style_ov["subtitle_font_size"] = new_sz
            descriptions.append(f"Increased subtitle size from {cur_font_size}px to {new_sz}px")

        m_pos = re.search(r"(?:move|put|place)\s+(?:captions?|subtitles?)\s+(?:to\s+|at\s+)?(\d{2})%", low)
        if m_pos:
            pct = max(22, min(88, int(m_pos.group(1))))
            next_style_ov["subtitle_position_y_pct"] = round(pct / 100.0, 2)
            descriptions.append(f"Moved caption vertical anchor to {pct}%")

        # 6. Film Burns, Grain, Zooms, Effects Removal
        if "film burn" in low or "light leak" in low:
            # Find natural punchline/beat timestamp on relative output clock (~65% through or peak '!/?' word)
            punch_t = round(max(0.4, cur_dur * 0.62), 2)
            punct_words = [
                w for w in words
                if str(w.get("word", "")).endswith(("!", "?"))
                and cur_start + 0.5 <= float(w.get("start", 0.0)) <= cur_end - 0.5
            ]
            if punct_words:
                punch_t = round(max(0.3, float(punct_words[-1]["start"]) - cur_start - 0.15), 2)
            eff = dict(next_style_ov.get("effects") or cur_effects)
            if "light leak" in low and "film burn" not in low:
                eff["light_leak_intensity"] = 0.42
                descriptions.append("Added warm analog light leak texture")
            else:
                eff["film_burn_intensity"] = 0.52
                eff["film_burn_on_hooks"] = True
                beat_list = [float(b) for b in eff.get("film_burn_times") or []]
                if "punchline" in low or "before" in low or not beat_list:
                    beat_list.append(punch_t)
                eff["film_burn_times"] = sorted({round(t, 2) for t in beat_list})[:4]
                descriptions.append(f"Added warm film burn transition beat around {punch_t:.2f}s")
            next_style_ov["effects"] = eff

        if "film grain" in low or "35mm grain" in low or "16mm grain" in low:
            eff = dict(next_style_ov.get("effects") or cur_effects)
            eff["film_grain_style"] = "16mm" if "16mm" in low else "35mm"
            eff["film_grain_intensity"] = 0.18
            next_style_ov["effects"] = eff
            descriptions.append(f"Enabled {eff['film_grain_style']} organic film grain")

        if any(k in low for k in ("reduce the zoom", "reduce zoom", "less zoom", "fewer zoom", "disable zoom", "no zoom", "remove zoom")):
            eff = dict(next_style_ov.get("effects") or cur_effects)
            no_zoom = any(k in low for k in ("disable", "no zoom", "remove zoom"))
            eff["zoom_strength"] = 1.0 if no_zoom else 1.03
            next_style_ov["effects"] = eff
            descriptions.append("Disabled punch-in zooms" if no_zoom else "Reduced punch-in zoom amplitude to 1.03x")

        if any(k in low for k in ("remove effects", "clear effects", "no effects", "clean original look")):
            next_style_ov["effects"] = EffectsConfig().zeroed(preserve=False).to_dict()
            descriptions.append("Cleared all film effects and color grading")

        # 7. Sound Design Commands
        if any(k in low for k in ("sound effects", "add sfx", "sound design", "cinematic sound")):
            snd = dict(next_style_ov.get("sound_design") or cur_sound)
            snd["sound_design_enabled"] = True
            snd["sfx_intensity"] = 0.42
            snd["film_burn_sfx"] = True
            snd["impact_on_hooks"] = True
            next_style_ov["sound_design"] = snd
            descriptions.append("Enabled synchronized subtle SFX & dialogue polish")
        elif any(k in low for k in ("mute sfx", "remove sound effects", "no sound effects", "original audio only")):
            snd = dict(next_style_ov.get("sound_design") or cur_sound)
            snd["sound_design_enabled"] = False
            snd["ambient_bed_intensity"] = 0.0
            next_style_ov["sound_design"] = snd
            descriptions.append("Disabled added SFX & ambient bed")

        if not descriptions:
            return {
                "clip_id": clip_id,
                "supported": False,
                "applied": False,
                "summary": (
                    f"Unsupported instruction '{raw_inst}'. ClipFlow only applies validated timeline, "
                    "typography, framing, sound, and effect adjustments."
                ),
                "warnings": [],
                "changes": {},
                "examples": SUPPORTED_NL_EXAMPLES,
                "clip": None,
            }

        # Validate proposed changes against campaign compliance guardrails before preview/apply!
        if next_style_ov != style_ov:
            director = EditingDirector()
            eff_obj = EffectsConfig.from_dict(next_style_ov.get("effects") or {})
            eff_checked, _, _, _, eff_overrides = director.apply_campaign_guardrails(
                campaign, eff_obj, allow_broll=False, overlay_allowed=True, punch_in_zoom=True
            )
            snd_obj = SoundDesignConfig.from_dict(next_style_ov.get("sound_design") or {})
            snd_checked, snd_overrides = director.apply_sound_guardrails(
                campaign, snd_obj, preserve_original_edit=eff_checked.preserve_original_edit
            )
            warnings.extend(eff_overrides)
            warnings.extend(snd_overrides)
            if eff_overrides and next_style_ov.get("effects"):
                next_style_ov["effects"] = eff_checked.to_dict()
            if snd_overrides and next_style_ov.get("sound_design"):
                next_style_ov["sound_design"] = snd_checked.to_dict()
            updates["style_overrides"] = next_style_ov

        updated_clip = None
        if apply and updates:
            updated_clip = self.review.update_clip(clip_id, updates, record_history=True)

        return {
            "clip_id": clip_id,
            "supported": True,
            "applied": bool(apply and updates),
            "summary": "; ".join(descriptions),
            "warnings": warnings,
            "changes": updates,
            "examples": SUPPORTED_NL_EXAMPLES,
            "clip": updated_clip,
        }
