from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
from typing import Any
import zipfile

from sqlalchemy import select

from clipflow.config import Settings
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, Clip, SourceMedia, TranscriptSegment
from clipflow.services.campaigns import evaluate_campaign_metrics
from clipflow.services.editor import _SOURCE_GAP_CLOCK, EditorService
from clipflow.services.ingestion import staged_file

logger = logging.getLogger("clipflow.review")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_srt_time(sec: float) -> str:
    seconds, ms = divmod(round(max(0.0, sec) * 1000), 1000)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_vtt_time(sec: float) -> str:
    return _fmt_srt_time(sec).replace(",", ".")


def _words_to_caption_cues(words: list[dict[str, Any]], max_words: int = 5) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    buf: list[dict[str, Any]] = []
    for w in words:
        if not str(w.get("word", "")).strip():
            continue
        buf.append(w)
        if len(buf) >= max_words or str(w["word"]).endswith((".", "!", "?", ",")):
            cues.append(
                {
                    "start": float(buf[0]["start"]),
                    "end": float(buf[-1]["end"]),
                    "text": " ".join(str(x["word"]).strip() for x in buf),
                }
            )
            buf = []
    if buf:
        cues.append(
            {
                "start": float(buf[0]["start"]),
                "end": float(buf[-1]["end"]),
                "text": " ".join(str(x["word"]).strip() for x in buf),
            }
        )
    return cues


class ReviewService:
    """Module 5: Human review, trim/caption/crop revisions, rule validator, explicit approval, and metadata export."""

    def __init__(self, db: DatabaseManager, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def list_clips(self, review_status: str | None = None, campaign_id: int | None = None) -> list[dict[str, Any]]:
        with self.db.session() as session:
            stmt = select(Clip).order_by(Clip.id.desc())
            if review_status:
                stmt = stmt.where(Clip.review_status == review_status)
            if campaign_id is not None:
                stmt = stmt.where(Clip.campaign_id == campaign_id)
            rows = session.scalars(stmt).all()
            return [EditorService.serialize_clip(r) for r in rows]

    def get_clip_detail(self, clip_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            segments = session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.source_id == clip.source_id)
                .order_by(TranscriptSegment.segment_index.asc())
            ).all()
            source_words: list[dict[str, Any]] = []
            for seg in segments:
                for w in json.loads(seg.words_json or "[]"):
                    if float(w["end"]) >= clip.trim_start_sec and float(w["start"]) <= clip.trim_end_sec:
                        source_words.append(w)

            data = EditorService.serialize_clip(clip)
            data["source_title"] = src.title if src else ""
            data["source_duration_sec"] = src.duration_sec if src else 0.0
            data["source_words"] = source_words
            return data

    @staticmethod
    def _extract_history_and_clean_style(raw_json: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            parsed = json.loads(raw_json or "{}")
            if not isinstance(parsed, dict):
                parsed = {}
        except Exception:
            parsed = {}
        raw_hist = parsed.pop("_history", None)
        hist = {
            "undo": list(raw_hist.get("undo", [])) if isinstance(raw_hist, dict) else [],
            "redo": list(raw_hist.get("redo", [])) if isinstance(raw_hist, dict) else [],
        }
        if isinstance(raw_hist, dict) and raw_hist.get("source_gap_clock") == _SOURCE_GAP_CLOCK:
            hist["source_gap_clock"] = _SOURCE_GAP_CLOCK
        return hist, parsed

    @classmethod
    def _capture_clip_snapshot(cls, clip: Clip) -> dict[str, Any]:
        _, clean_style = cls._extract_history_and_clean_style(getattr(clip, "style_overrides_json", None))
        return {
            "trim_start_sec": clip.trim_start_sec,
            "trim_end_sec": clip.trim_end_sec,
            "crop_mode": clip.crop_mode,
            "crop_x_bias": clip.crop_x_bias,
            "remove_silence": clip.remove_silence,
            "disclosure_text_override": clip.disclosure_text_override,
            "captions_override_json": clip.captions_override_json,
            "template_id": clip.template_id,
            "campaign_id": clip.campaign_id,
            "platform_target": getattr(clip, "platform_target", "universal_vertical"),
            "render_quality": getattr(clip, "render_quality", "final"),
            "hook_text": getattr(clip, "hook_text", None),
            "hook_style": getattr(clip, "hook_style", "animated_headline"),
            "hook_duration_sec": getattr(clip, "hook_duration_sec", 2.5),
            "style_overrides": clean_style,
        }

    @staticmethod
    def _encode_style_with_history(clean_style: dict[str, Any], hist: dict[str, Any]) -> str | None:
        payload = dict(clean_style)
        if hist.get("undo") or hist.get("redo") or hist.get("source_gap_clock") == _SOURCE_GAP_CLOCK:
            payload["_history"] = {
                "undo": hist.get("undo", [])[-25:],
                "redo": hist.get("redo", [])[-25:],
                **({"source_gap_clock": _SOURCE_GAP_CLOCK}
                   if hist.get("source_gap_clock") == _SOURCE_GAP_CLOCK else {}),
            }
        return json.dumps(payload, sort_keys=True) if payload else None

    @classmethod
    def _apply_clip_snapshot(cls, clip: Clip, snap: dict[str, Any], hist: dict[str, Any]) -> None:
        clip.trim_start_sec = float(snap["trim_start_sec"])
        clip.trim_end_sec = float(snap["trim_end_sec"])
        clip.crop_mode = str(snap["crop_mode"])
        clip.crop_x_bias = float(snap["crop_x_bias"])
        clip.remove_silence = bool(snap["remove_silence"])
        clip.disclosure_text_override = snap.get("disclosure_text_override")
        clip.captions_override_json = snap.get("captions_override_json")
        clip.template_id = snap.get("template_id")
        clip.campaign_id = snap.get("campaign_id")
        clip.platform_target = str(snap.get("platform_target") or "universal_vertical")
        clip.render_quality = str(snap.get("render_quality") or "final")
        clip.hook_text = snap.get("hook_text")
        clip.hook_style = str(snap.get("hook_style") or "animated_headline")
        clip.hook_duration_sec = float(snap.get("hook_duration_sec") or 2.5)
        clip.style_overrides_json = cls._encode_style_with_history(dict(snap.get("style_overrides") or {}), hist)
        clip.render_status = "draft"
        clip.output_video_path = None
        clip.thumbnail_path = None
        clip.rendered_width = clip.rendered_height = None
        clip.encoder_used = None
        clip.rendered_duration_sec = None
        clip.review_status = "pending_review"
        clip.compliance_status = "unchecked"
        clip.approved_by = None
        clip.approved_at = None

    def update_clip(self, clip_id: int, updates: dict[str, Any], *, record_history: bool = True) -> dict[str, Any]:
        structural_fields = {
            "trim_start_sec",
            "trim_end_sec",
            "crop_mode",
            "crop_x_bias",
            "remove_silence",
            "disclosure_text_override",
            "captions_override",
            "template_id",
            "campaign_id",
            "platform_target",
            "render_quality",
            "broll_path",
            "broll_start_sec",
            "broll_end_sec",
            "hook_text",
            "hook_style",
            "hook_duration_sec",
            "style_overrides",
        }
        changed_structural = False
        changed_metadata = False

        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")

            EditorService.guard_distribution_edit(session, clip_id)
            if clip.render_status == "rendering":
                raise ValueError("Wait for the active render before editing this clip.")
            hist, clean_style_before = self._extract_history_and_clean_style(getattr(clip, "style_overrides_json", None))
            pre_snapshot = self._capture_clip_snapshot(clip)
            timeline_changed = any(
                key in updates and updates[key] is not None and updates[key] != getattr(clip, key)
                for key in ("trim_start_sec", "trim_end_sec", "remove_silence", "template_id")
            )
            if timeline_changed:
                clip.captions_override_json = None
            for key, val in updates.items():
                if val is None and key not in (
                    "disclosure_text_override",
                    "campaign_id",
                    "template_id",
                    "broll_path",
                    "broll_start_sec",
                    "broll_end_sec",
                    "hook_text",
                    "style_overrides",
                ):
                    continue
                if key == "style_overrides":
                    clean_val = {k: v for k, v in (val or {}).items() if k != "_history"} if val else {}
                    if clean_val != clean_style_before:
                        clip.style_overrides_json = self._encode_style_with_history(clean_val, hist)
                        clean_style_before = clean_val
                        changed_structural = True
                    continue
                if key == "hashtags":
                    tags = [str(h).strip() for h in val if str(h).strip()]
                    changed_metadata |= tags != json.loads(clip.hashtags_json or "[]")
                    clip.hashtags_json = json.dumps(tags)
                elif key == "captions_override":
                    if timeline_changed:
                        continue  # The editor sent timings from the old preview.
                    if val != json.loads(clip.captions_override_json or "[]"):
                        clip.captions_override_json = json.dumps(val, ensure_ascii=False)
                        changed_structural = True
                elif key == "compliance_attestations":
                    att = {str(k): bool(v) for k, v in dict(val or {}).items()}
                    old_att = json.loads(getattr(clip, "compliance_attestations_json", "{}") or "{}")
                    if att != old_att:
                        clip.compliance_attestations_json = json.dumps(att)
                        changed_metadata = True
                elif hasattr(clip, key):
                    if getattr(clip, key) != val and key in structural_fields:
                        changed_structural = True
                    changed_metadata |= key in {"title", "description"} and getattr(clip, key) != val
                    setattr(clip, key, val)

            if clip.trim_end_sec <= clip.trim_start_sec:
                raise ValueError("trim_end_sec must be greater than trim_start_sec.")

            src = session.get(SourceMedia, clip.source_id)
            if clip.trim_start_sec < 0 or clip.trim_end_sec > src.duration_sec + 0.001:
                raise ValueError("Trim must lie inside the source duration.")
            if changed_structural:
                if record_history:
                    hist["undo"].append(pre_snapshot)
                    hist["undo"] = hist["undo"][-25:]
                    hist["redo"] = []
                    clip.style_overrides_json = self._encode_style_with_history(clean_style_before, hist)
                clip.render_status = "draft"
                clip.output_video_path = None
                clip.thumbnail_path = None
                clip.rendered_width = clip.rendered_height = None
                clip.encoder_used = None
                clip.rendered_duration_sec = None
            if changed_structural or changed_metadata:
                clip.review_status = "pending_review"
                clip.compliance_status = "unchecked"
                clip.approved_by = None
                clip.approved_at = None

            session.flush()
            session.refresh(clip)
            return EditorService.serialize_clip(clip)

    def undo_clip_edit(self, clip_id: int) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            EditorService.guard_distribution_edit(session, clip_id)
            hist, _ = self._extract_history_and_clean_style(getattr(clip, "style_overrides_json", None))
            if not hist["undo"]:
                raise ValueError("Nothing left to undo on this clip.")
            current_snap = self._capture_clip_snapshot(clip)
            prev_snap = hist["undo"].pop()
            hist["redo"].append(current_snap)
            self._apply_clip_snapshot(clip, prev_snap, hist)
            session.flush()
            session.refresh(clip)
            return EditorService.serialize_clip(clip)

    def redo_clip_edit(self, clip_id: int) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            EditorService.guard_distribution_edit(session, clip_id)
            hist, _ = self._extract_history_and_clean_style(getattr(clip, "style_overrides_json", None))
            if not hist["redo"]:
                raise ValueError("Nothing left to redo on this clip.")
            current_snap = self._capture_clip_snapshot(clip)
            next_snap = hist["redo"].pop()
            hist["undo"].append(current_snap)
            self._apply_clip_snapshot(clip, next_snap, hist)
            session.flush()
            session.refresh(clip)
            return EditorService.serialize_clip(clip)

    def validate_compliance(
        self,
        clip_id: int,
        user_country: str | None = None,
        *,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
        transaction=None,
    ) -> dict[str, Any]:
        checks: list[dict[str, str]] = []
        eff_creator = (user_country or creator_country or "IN").upper().strip()
        with (nullcontext(transaction) if transaction is not None else self.db.session(immediate=True)) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            src = session.get(SourceMedia, clip.source_id)
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None

            # 1. Source permission check
            if not src or not src.permission_verified:
                checks.append({
                    "rule_id": "source_permission",
                    "severity": "error",
                    "message": "Source footage usage permission is not verified.",
                })
            else:
                allowed_camps = json.loads(src.allowed_campaign_ids_json or "[]")
                if allowed_camps and clip.campaign_id not in allowed_camps:
                    checks.append({
                        "rule_id": "source_campaign_scope",
                        "severity": "error",
                        "message": f"Source footage is restricted to campaigns {allowed_camps}, not #{clip.campaign_id}.",
                    })
                else:
                    checks.append({
                        "rule_id": "source_permission",
                        "severity": "pass",
                        "message": f"Source permission verified ({src.ownership_type}).",
                    })

                if getattr(src, "transcription_reliability", "unknown") == "unreliable" and not clip.captions_override_json:
                    checks.append({
                        "rule_id": "transcript_reliability",
                        "severity": "warning",
                        "message": (
                            "Source transcript reliability is low; automatic captions and hooks were withheld. "
                            "Verify audio language or supply edited captions before publishing."
                        ),
                    })

            # 2. Rendered output check
            video_exists = bool(clip.output_video_path and Path(clip.output_video_path).exists())
            if clip.render_status != "rendered" or not video_exists:
                checks.append({
                    "rule_id": "render_ready",
                    "severity": "error",
                    "message": "Clip has not been rendered to a final MP4 yet.",
                })
            else:
                checks.append({
                    "rule_id": "render_ready",
                    "severity": "pass",
                    "message": f"Rendered video present ({clip.rendered_width}x{clip.rendered_height}, {clip.rendered_duration_sec}s).",
                })

            # 3. Vertical 9:16 resolution & final quality check (block draft previews from approval)
            if video_exists:
                is_draft = getattr(clip, "render_quality", "final") == "draft"
                if clip.rendered_width == 1080 and clip.rendered_height == 1920 and not is_draft:
                    checks.append({
                        "rule_id": "vertical_format",
                        "severity": "pass",
                        "message": "Verified final 1080x1920 (9:16) vertical output.",
                    })
                else:
                    checks.append({
                        "rule_id": "vertical_format",
                        "severity": "error",
                        "message": (
                            f"Output is a draft preview ({clip.rendered_width}x{clip.rendered_height}); run a final 1080x1920 render before approval."
                            if is_draft
                            else f"Output resolution is {clip.rendered_width}x{clip.rendered_height}, expected 1080x1920."
                        ),
                    })

            eff_dur = float(clip.rendered_duration_sec or (clip.trim_end_sec - clip.trim_start_sec))
            hashtags = [h.lower() for h in json.loads(clip.hashtags_json or "[]")]
            desc_lower = (clip.description or "").lower()
            title_lower = (clip.title or "").lower()

            captions_text = ""
            if clip.captions_override_json:
                try:
                    c_words = json.loads(clip.captions_override_json)
                    captions_text = " ".join(str(w.get("word", "")) for w in c_words).lower()
                except Exception:
                    pass

            if campaign is not None:
                c_eval = evaluate_campaign_metrics(
                    campaign,
                    user_country=user_country,
                    creator_country=eff_creator,
                    audience_country=audience_country,
                )
                if not c_eval["eligible_for_user"]:
                    checks.append({
                        "rule_id": "campaign_active_eligible",
                        "severity": "error",
                        "message": f"Campaign is not eligible for publishing: flags={c_eval['flags']}.",
                    })
                else:
                    checks.append({
                        "rule_id": "campaign_active_eligible",
                        "severity": "pass",
                        "message": (
                            f"Campaign '{campaign.title}' is active and eligible "
                            f"(creator={eff_creator}, audience={audience_country})."
                        ),
                    })

                if eff_dur < campaign.min_clip_duration_sec or eff_dur > campaign.max_clip_duration_sec:
                    checks.append({
                        "rule_id": "clip_duration",
                        "severity": "error",
                        "message": f"Duration {eff_dur:.1f}s is outside campaign window [{campaign.min_clip_duration_sec}s, {campaign.max_clip_duration_sec}s].",
                    })
                else:
                    checks.append({
                        "rule_id": "clip_duration",
                        "severity": "pass",
                        "message": f"Duration {eff_dur:.1f}s fits campaign range [{campaign.min_clip_duration_sec}s, {campaign.max_clip_duration_sec}s].",
                    })

                if campaign.disclosure_required:
                    disc_text = (clip.disclosure_text_override or campaign.disclosure_text or "").strip()
                    has_disc = bool(disc_text) or ("#ad" in desc_lower) or ("paid partnership" in desc_lower)
                    if not has_disc:
                        checks.append({
                            "rule_id": "disclosure_required",
                            "severity": "error",
                            "message": "Campaign requires paid partnership / #ad disclosure overlay or caption.",
                        })
                    else:
                        checks.append({
                            "rule_id": "disclosure_required",
                            "severity": "pass",
                            "message": f"Disclosure configured: '{disc_text or '#ad'}'.",
                        })

                req_tags = [str(t).strip() for t in json.loads(campaign.required_hashtags_json or "[]") if str(t).strip()]
                present_tags = set(hashtags) | set(re.findall(r"#\w+", desc_lower))
                missing_tags = [t for t in req_tags if t.lower() not in present_tags]
                if missing_tags:
                    checks.append({
                        "rule_id": "required_hashtags",
                        "severity": "error",
                        "message": f"Missing required campaign hashtags: {', '.join(missing_tags)}.",
                    })
                elif req_tags:
                    checks.append({
                        "rule_id": "required_hashtags",
                        "severity": "pass",
                        "message": f"All required hashtags included ({', '.join(req_tags)}).",
                    })

                req_mentions = [str(m).strip() for m in json.loads(campaign.required_mentions_json or "[]") if str(m).strip()]
                present_mentions = set(re.findall(r"@\w+(?:\.\w+)*", desc_lower))
                missing_mentions = [m for m in req_mentions if m.lower() not in present_mentions]
                if missing_mentions:
                    checks.append({
                        "rule_id": "required_mentions",
                        "severity": "error",
                        "message": f"Missing required mentions in description: {', '.join(missing_mentions)}.",
                    })

                forbidden = [str(w).strip().lower() for w in json.loads(campaign.forbidden_words_json or "[]") if str(w).strip()]
                combined_text = f"{title_lower} {desc_lower} {captions_text}"
                hits = [w for w in forbidden if re.search(rf"\b{re.escape(w)}\b", combined_text)]
                if hits:
                    checks.append({
                        "rule_id": "forbidden_words",
                        "severity": "error",
                        "message": f"Forbidden terms detected: {', '.join(hits)}.",
                    })
                elif forbidden:
                    checks.append({
                        "rule_id": "forbidden_words",
                        "severity": "pass",
                        "message": "No forbidden campaign words detected.",
                    })

                attestations = json.loads(getattr(clip, "compliance_attestations_json", "{}") or "{}")
                unverified_fields = [
                    str(f).strip()
                    for f in json.loads(getattr(campaign, "unverified_fields_json", "[]") or "[]")
                    if str(f).strip()
                ]
                pending_unverified = [
                    f for f in unverified_fields if not (attestations.get(f) or attestations.get(f"verified_{f}"))
                ]
                if pending_unverified:
                    checks.append({
                        "rule_id": "unverified_campaign_terms",
                        "severity": "error",
                        "message": (
                            "Campaign contains unverified requirements ("
                            + ", ".join(pending_unverified)
                            + "); verify campaign page and attest explicitly before approval."
                        ),
                    })

                aspect_req = (campaign.aspect_ratio or "").strip().lower()
                if aspect_req in {"", "unknown", "tbd", "unverified"}:
                    checks.append({
                        "rule_id": "aspect_ratio",
                        "severity": "error",
                        "message": "Campaign aspect ratio requirement is unknown or unverified.",
                    })

                music_policy = (campaign.music_policy or "").strip().lower()
                style_ov_chk = json.loads(getattr(clip, "style_overrides_json", "") or "{}") if getattr(clip, "style_overrides_json", None) else {}
                snd_chk = style_ov_chk.get("sound_design") or style_ov_chk.get("sound") or {}
                if music_policy == "original_only" and snd_chk.get("background_music_path"):
                    checks.append({
                        "rule_id": "music_prohibited_by_campaign",
                        "severity": "error",
                        "message": "Added background music configured, but campaign requires original audio only.",
                    })
                if music_policy in {"", "unknown", "tbd", "unverified"}:
                    checks.append({
                        "rule_id": "music_policy",
                        "severity": "error",
                        "message": "Campaign music policy is unknown or unverified; verify before approval.",
                    })
                elif attestations.get("music_policy"):
                    checks.append({
                        "rule_id": "music_policy",
                        "severity": "pass",
                        "message": f"Creator attested music policy compliance ({campaign.music_policy}).",
                    })
                else:
                    checks.append({
                        "rule_id": "music_policy",
                        "severity": "warning",
                        "message": f"Music policy '{campaign.music_policy}' is unverified automatically; confirm audio compliance.",
                    })

                if not campaign.watermark_allowed:
                    if attestations.get("no_watermarks"):
                        checks.append({
                            "rule_id": "watermark_policy",
                            "severity": "pass",
                            "message": "Creator attested clip has no prohibited third-party watermarks.",
                        })
                    else:
                        checks.append({
                            "rule_id": "watermark_policy",
                            "severity": "warning",
                            "message": "Campaign prohibits watermarks — manually confirm no platform/source watermarks remain.",
                        })

                for field_name, label in (
                    ("footage_rules", "Footage rules"),
                    ("editing_rules", "Editing rules"),
                    ("eligibility_requirements", "Eligibility requirements"),
                ):
                    text_val = (getattr(campaign, field_name, "") or "").strip()
                    if text_val:
                        # Automatic guardrail check: disallow configured B-roll when footage rules forbid outside footage
                        if (
                            field_name == "footage_rules"
                            and getattr(clip, "broll_path", None)
                            and any(p in text_val.lower() for p in ("no outside footage", "no external footage", "no b-roll", "no broll", "no stock"))
                        ):
                            checks.append({
                                "rule_id": "broll_prohibited_by_campaign",
                                "severity": "error",
                                "message": "B-roll asset attached, but campaign footage rules forbid external/stock footage.",
                            })
                        if attestations.get(field_name):
                            checks.append({
                                "rule_id": field_name,
                                "severity": "pass",
                                "message": f"{label} attested by creator: {text_val[:120]}",
                            })
                        else:
                            checks.append({
                                "rule_id": field_name,
                                "severity": "error",
                                "message": (
                                    f"{label} require manual verification and cannot auto-pass: "
                                    f"'{text_val[:140]}'. Attest '{field_name}' to confirm compliance."
                                ),
                            })
            else:
                if eff_dur < 5.0 or eff_dur > 180.0:
                    checks.append({
                        "rule_id": "clip_duration",
                        "severity": "warning",
                        "message": f"Duration {eff_dur:.1f}s is unusual for short-form platforms (recommended 20-60s).",
                    })
                else:
                    checks.append({
                        "rule_id": "clip_duration",
                        "severity": "pass",
                        "message": f"Duration {eff_dur:.1f}s valid for short-form distribution.",
                    })

            has_errors = any(c["severity"] == "error" for c in checks)
            warning_rules = [c["rule_id"] for c in checks if c["severity"] == "warning"]
            clip.compliance_status = "failed" if has_errors else "passed"
            clip.compliance_results_json = json.dumps(checks)
            session.flush()

        return {
            "clip_id": clip_id,
            "compliance_status": "failed" if has_errors else "passed",
            "passed": not has_errors,
            "unverified_warnings": warning_rules,
            "checks": checks,
        }

    def approve_clip(
        self,
        clip_id: int,
        *,
        approved_by: str = "creator",
        review_notes: str = "",
        user_country: str | None = None,
        creator_country: str = "IN",
        audience_country: str = "GLOBAL",
        attestations: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        eff_creator = (user_country or creator_country or "IN").upper().strip()
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            if attestations:
                existing_att = json.loads(getattr(clip, "compliance_attestations_json", "{}") or "{}")
                for k, v in attestations.items():
                    existing_att[str(k)] = bool(v)
                clip.compliance_attestations_json = json.dumps(existing_att)
                session.flush()
            validation = self.validate_compliance(
                clip_id,
                user_country=user_country,
                creator_country=eff_creator,
                audience_country=audience_country,
                transaction=session,
            )
            if not validation["passed"]:
                errors = [c["message"] for c in validation["checks"] if c["severity"] == "error"]
                raise ValueError(f"Clip failed compliance validation and cannot be approved: {'; '.join(errors)}")

            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            expected_payout = 0.0
            if campaign is not None:
                c_eval = evaluate_campaign_metrics(
                    campaign,
                    user_country=user_country,
                    creator_country=eff_creator,
                    audience_country=audience_country,
                )
                expected_payout = float(c_eval["expected_net_per_clip_usd"])

            clip.review_status = "approved"
            clip.approved_by = approved_by.strip() or "creator"
            clip.approved_at = _utcnow()
            clip.review_notes = review_notes
            clip.expected_payout_snapshot_usd = expected_payout
            session.flush()
            session.refresh(clip)
            return EditorService.serialize_clip(clip)

    def reject_clip(
        self,
        clip_id: int,
        review_notes: str = "",
        rejection_reason: str = "",
    ) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            EditorService.guard_distribution_edit(session, clip_id)
            clip.review_status = "rejected"
            clip.approved_by = None
            clip.approved_at = None
            clip.review_notes = review_notes
            if rejection_reason:
                clip.rejection_reason = rejection_reason
            elif review_notes:
                clip.rejection_reason = review_notes
            session.flush()
            session.refresh(clip)
            return EditorService.serialize_clip(clip)

    def export_metadata_bundle(self, clip_id: int) -> dict[str, Any]:
        with self.db.session(immediate=True) as session:
            clip = session.get(Clip, clip_id)
            if not clip:
                raise KeyError(f"Clip {clip_id} not found.")
            campaign = session.get(Campaign, clip.campaign_id) if clip.campaign_id else None
            words = json.loads(clip.captions_override_json or "[]")
            hashtags = json.loads(clip.hashtags_json or "[]")

            export_dir = self.settings.exports_dir / f"clip_{clip_id}"
            export_dir.mkdir(parents=True, exist_ok=True)

            cues = _words_to_caption_cues(words)
            srt_lines: list[str] = []
            vtt_lines: list[str] = ["WEBVTT", ""]
            for idx, cue in enumerate(cues, start=1):
                srt_lines.extend([
                    str(idx),
                    f"{_fmt_srt_time(cue['start'])} --> {_fmt_srt_time(cue['end'])}",
                    cue["text"],
                    "",
                ])
                vtt_lines.extend([
                    f"{_fmt_vtt_time(cue['start'])} --> {_fmt_vtt_time(cue['end'])}",
                    cue["text"],
                    "",
                ])

            srt_path = export_dir / f"clip_{clip_id}.srt"
            vtt_path = export_dir / f"clip_{clip_id}.vtt"
            srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
            vtt_path.write_text("\n".join(vtt_lines), encoding="utf-8")

            full_caption_text = " ".join(str(w.get("word", "")) for w in words).strip()
            tags_str = " ".join(hashtags)
            post_copy = (
                f"TITLE:\n{clip.title}\n\n"
                f"DESCRIPTION:\n{clip.description}\n\n"
                f"HASHTAGS:\n{tags_str}\n\n"
                f"DISCLOSURE:\n{clip.disclosure_text_override or (campaign.disclosure_text if campaign else 'None')}\n\n"
                f"TRANSCRIPT:\n{full_caption_text}\n"
            )
            copy_path = export_dir / "post_copy.txt"
            copy_path.write_text(post_copy, encoding="utf-8")

            meta = {
                "clip_id": clip.id,
                "title": clip.title,
                "description": clip.description,
                "hashtags": hashtags,
                "disclosure": clip.disclosure_text_override or (campaign.disclosure_text if campaign else None),
                "campaign_id": clip.campaign_id,
                "campaign_title": campaign.title if campaign else None,
                "review_status": clip.review_status,
                "compliance_status": clip.compliance_status,
                "duration_sec": clip.rendered_duration_sec,
                "resolution": f"{clip.rendered_width}x{clip.rendered_height}",
                "transcript": full_caption_text,
            }
            meta_path = export_dir / "metadata.json"
            meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

            zip_path = export_dir / f"clip_{clip_id}_bundle.zip"
            with staged_file(export_dir, ".zip") as stage:
                with zipfile.ZipFile(stage, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.write(srt_path, arcname=srt_path.name)
                    zf.write(vtt_path, arcname=vtt_path.name)
                    zf.write(copy_path, arcname=copy_path.name)
                    zf.write(meta_path, arcname=meta_path.name)
                    if clip.output_video_path and Path(clip.output_video_path).exists():
                        zf.write(clip.output_video_path, arcname=Path(clip.output_video_path).name, compress_type=zipfile.ZIP_STORED)
                stage.replace(zip_path)

            return {
                "clip_id": clip_id,
                "export_dir": str(export_dir),
                "srt_path": str(srt_path),
                "vtt_path": str(vtt_path),
                "metadata_path": str(meta_path),
                "copy_path": str(copy_path),
                "bundle_zip_path": str(zip_path),
                "srt_preview": "\n".join(srt_lines[:24]),
            }
