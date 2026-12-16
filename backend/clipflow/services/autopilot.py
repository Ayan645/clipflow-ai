from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select

from clipflow.config import Settings
from clipflow.db.database import DatabaseManager
from clipflow.db.models import BackgroundJob, Campaign, Clip, EditingTemplate, MomentCandidate, SourceMedia
from clipflow.services.campaigns import evaluate_campaign_metrics
from clipflow.services.director import EditingDirector
from clipflow.services.distribution import DistributionService
from clipflow.services.editor import EditorService
from clipflow.services.ingestion import IngestionService
from clipflow.services.moments import MomentDetectionService, compute_wav_energy_bins
from clipflow.services.review import ReviewService
from clipflow.services.transcription import TranscriptionService

logger = logging.getLogger("clipflow.autopilot")


class AutopilotService:
    """
    Phase 2D: Unified 14-step automated clipping pipeline built over persistent SQLite jobs.
    Reuses cached audio/transcripts/scene boundaries and requires explicit human approval
    before external distribution.
    """

    def __init__(
        self,
        db: DatabaseManager,
        settings: Settings,
        ingestion: IngestionService,
        transcription: TranscriptionService,
        moments: MomentDetectionService,
        editor: EditorService,
        review: ReviewService,
        distribution: DistributionService,
    ) -> None:
        self.db = db
        self.settings = settings
        self.ingestion = ingestion
        self.transcription = transcription
        self.moments = moments
        self.editor = editor
        self.review = review
        self.distribution = distribution
        self.director = EditingDirector()

    def _load_job_manifest(self, job_id: int | None) -> dict[str, Any]:
        if not job_id:
            return {}
        with self.db.session() as session:
            job = session.get(BackgroundJob, job_id)
            if not job or not job.result_json:
                return {}
            try:
                data = json.loads(job.result_json)
                if isinstance(data, dict) and data.get("_autopilot_manifest"):
                    return data
            except Exception:
                return {}
        return {}

    def _save_job_manifest(self, job_id: int | None, manifest: dict[str, Any], session) -> None:
        if not job_id:
            return
        payload = {"_autopilot_manifest": True, **manifest}
        job = session.get(BackgroundJob, job_id)
        if job is None:
            raise KeyError(f"Production job {job_id} no longer exists.")
        job.result_json = json.dumps(payload, ensure_ascii=False)

    def run_production_pipeline(
        self,
        *,
        campaign_id: int | None = None,
        source_id: int | None = None,
        file_path: str | None = None,
        source_url: str | None = None,
        permission_verified: bool = False,
        rights_holder: str = "",
        license_reference: str = "",
        language_hint: str | None = None,
        template_id: int | None = None,
        top_n: int = 3,
        preview_quality: str = "draft",
        use_gemini: bool = False,
        social_account_label: str = "primary_account",
        job_id: int | None = None,
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        eff_creator = self.settings.effective_creator_country()
        eff_audience = self.settings.audience_country
        manifest = self._load_job_manifest(job_id)
        if source_id is None and manifest.get("source_id") is not None:
            source_id = int(manifest["source_id"])

        if campaign_id is not None:
            with self.db.session() as session:
                camp = session.get(Campaign, campaign_id)
                if camp is None:
                    raise KeyError(f"Campaign {campaign_id} not found.")
                ev = evaluate_campaign_metrics(
                    camp,
                    user_country=eff_creator,
                    creator_country=eff_creator,
                    audience_country=eff_audience,
                )
                if not ev["eligible_for_user"]:
                    raise ValueError(f"Campaign #{campaign_id} is not currently eligible: {ev['flags']}.")

        # Step 1: Resolve or ingest authorized footage
        if progress_cb:
            progress_cb(5.0, "step1_verifying_source_authorization")

        if source_id is None:
            if file_path:
                ing = self.ingestion.ingest_local_file(
                    file_path,
                    permission_verified=permission_verified,
                    rights_holder=rights_holder,
                    license_reference=license_reference,
                    allowed_campaign_ids=[campaign_id] if campaign_id else None,
                    language_hint=language_hint,
                )
                source_id = int(ing["source"]["id"])
            elif source_url:
                ing = self.ingestion.ingest_campaign_download(
                    source_url,
                    permission_verified=permission_verified,
                    rights_holder=rights_holder,
                    license_reference=license_reference,
                    allowed_campaign_ids=[campaign_id] if campaign_id else None,
                    language_hint=language_hint,
                )
                source_id = int(ing["source"]["id"])
            else:
                raise ValueError("Provide source_id, file_path, or source_url.")

        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            if not src.permission_verified:
                raise PermissionError(
                    f"Source #{source_id} does not have verified clipping permission. Verify rights before running Autopilot."
                )
            allowed = json.loads(src.allowed_campaign_ids_json or "[]")
            if allowed and campaign_id not in allowed:
                raise PermissionError("Source permission does not cover the selected campaign.")
            t_status = src.transcription_status

        # Step 2: Audio extraction + transcript generation (reuses cached WAV/JSON cleanly)
        if progress_cb:
            progress_cb(18.0, "step2_transcribing_audio")
        if t_status != "completed":
            self.transcription.transcribe_source(source_id, language_hint=language_hint)

        with self.db.session() as session:
            src_after = session.get(SourceMedia, source_id)
            rel_status = getattr(src_after, "transcription_reliability", "unknown") if src_after else "unknown"
            rel_diag_raw = getattr(src_after, "transcription_diagnostics_json", "{}") if src_after else "{}"
        if rel_status == "unreliable":
            try:
                reasons = (json.loads(rel_diag_raw or "{}").get("reliability") or {}).get("reasons") or []
            except Exception:
                reasons = []
            reason_str = ", ".join(str(r) for r in reasons) or "low acoustic/language confidence"
            raise ValueError(
                f"Transcript is unreliable ({reason_str}); blocked automatic hook, title, and caption generation. "
                "Verify spoken audio or specify an explicit language_hint and re-transcribe."
            )

        # Steps 3-4: Full-video highlight detection + ranking (or reuse persisted retry manifest)
        if progress_cb:
            progress_cb(38.0, "step3_4_analyzing_full_video_moments")
        eff_top_n = max(1, min(8, int(top_n)))
        saved_moment_ids = [int(mid) for mid in manifest.get("selected_moment_ids") or []]
        completed_clips: dict[str, int] = {
            str(k): int(v) for k, v in (manifest.get("completed_clips") or {}).items()
        }
        analysis_method = str(manifest.get("analysis_method") or "local_heuristic")
        selected_moments: list[dict[str, Any]] = []

        if saved_moment_ids:
            by_id = {
                int(m["id"]): m
                for m in self.moments.list_moments(source_id=source_id, campaign_id=campaign_id)
                if int(m["id"]) in saved_moment_ids and m["campaign_id"] == campaign_id
            }
            selected_moments = [by_id[mid] for mid in saved_moment_ids if mid in by_id][:eff_top_n]

        if not selected_moments:
            det = self.moments.detect_moments(
                source_id,
                campaign_id=campaign_id,
                max_candidates=max(eff_top_n * 2, 6),
                use_gemini=use_gemini,
            )
            analysis_method = str(det.get("analysis_method") or "local_heuristic")
            current_ids = set(det["created_moment_ids"])
            selected_moments = [
                moment for moment in self.moments.list_moments(source_id=source_id, campaign_id=campaign_id)
                if moment["id"] in current_ids and moment["campaign_id"] == campaign_id
            ][:eff_top_n]
            if not selected_moments:
                raise ValueError("No clip-worthy speech moments found in source.")
            manifest = {
                "source_id": source_id,
                "campaign_id": campaign_id,
                "analysis_method": analysis_method,
                "selected_moment_ids": [int(m["id"]) for m in selected_moments],
                "completed_clips": completed_clips,
            }
            if job_id:
                with self.db.session(immediate=True) as session:
                    self._save_job_manifest(job_id, manifest, session)

        # Steps 5-11: Create clips (idempotent across retries), reframe, captions, render previews, validate
        eff_quality = "final" if preview_quality == "final" else "draft"
        produced: list[dict[str, Any]] = []
        total = len(selected_moments)

        # Preload WAV energy bins + source path once for intelligent Editing Director styling
        energy_bins: list[float] = []
        src_path: Path | None = None
        with self.db.session() as session:
            s_obj = session.get(SourceMedia, source_id)
            if s_obj:
                src_path = Path(s_obj.managed_path) if s_obj.managed_path else None
                if s_obj.audio_wav_path:
                    energy_bins = compute_wav_energy_bins(Path(s_obj.audio_wav_path), bin_sec=0.5)

        for idx, moment in enumerate(selected_moments):
            mid = int(moment["id"])
            base_pct = 50.0 + (45.0 * (idx / max(1, total)))
            if progress_cb:
                progress_cb(round(base_pct, 1), f"step5_11_producing_clip_{idx+1}_of_{total}")

            existing_clip_id = completed_clips.get(str(mid))
            reused_rendered = False
            target_clip_id: int | None = None
            render_info: dict[str, Any] = {}

            if existing_clip_id is not None:
                with self.db.session() as session:
                    c_row = session.get(Clip, int(existing_clip_id))
                    if c_row and c_row.source_id == source_id and c_row.campaign_id == campaign_id:
                        target_clip_id = int(c_row.id)
                        if (
                            c_row.render_status == "rendered"
                            and getattr(c_row, "render_quality", "draft") == eff_quality
                            and c_row.output_video_path
                            and Path(c_row.output_video_path).exists()
                        ):
                            reused_rendered = True
                            render_info = {
                                "duration_sec": float(c_row.rendered_duration_sec or 0.0),
                                "layout_used": "reused_from_manifest",
                            }

            if target_clip_id is None:
                eff_tpl_id = template_id
                dir_kwargs: dict[str, Any] = {}
                with self.db.session() as session:
                    camp_row = session.get(Campaign, campaign_id) if campaign_id else None
                    m_row = session.get(MomentCandidate, mid)
                    explicit_tpl = session.get(EditingTemplate, template_id) if template_id else None
                    decision = self.director.direct_clip(
                        campaign=camp_row,
                        moment=m_row,
                        template=explicit_tpl,
                        source_path=src_path,
                        energy_bins=energy_bins,
                        fallback_title=moment.get("suggested_title", ""),
                    )
                    if eff_tpl_id is None:
                        matched_tpl = session.scalar(
                            select(EditingTemplate).where(EditingTemplate.subtitle_style == decision.subtitle_style).limit(1)
                        )
                        if matched_tpl is not None:
                            eff_tpl_id = matched_tpl.id
                    single_word_styles = {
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
                    dir_kwargs = {
                        "hook_text": decision.hook_text,
                        "hook_style": decision.hook_style,
                        "hook_duration_sec": decision.hook_duration_sec,
                        "crop_mode": decision.framing_mode,
                        "style_overrides": {
                            "subtitle_style": decision.subtitle_style,
                            "caption_mode": (
                                "single_word"
                                if decision.subtitle_style in single_word_styles
                                else "auto"
                            ),
                            "wide_framing_mode": decision.wide_framing_mode,
                            "punch_in_zoom": decision.punch_in_zoom,
                            "effects": decision.effects.to_dict(),
                            "sound_design": decision.sound.to_dict(),
                        },
                    }
                with self.db.session(immediate=True) as session:
                    clip = self.editor.create_clip_from_moment(
                        source_id=source_id,
                        moment_id=mid,
                        campaign_id=campaign_id,
                        template_id=eff_tpl_id,
                        render_quality=eff_quality,
                        social_account_label=social_account_label,
                        transaction=session,
                        **dir_kwargs,
                    )
                    target_clip_id = int(clip["id"])
                    completed_clips[str(mid)] = target_clip_id
                    manifest["completed_clips"] = completed_clips
                    self._save_job_manifest(job_id, manifest, session)

            if not reused_rendered:
                render_info = self.editor.render_clip(target_clip_id, quality=eff_quality)

            validation = self.review.validate_compliance(
                target_clip_id,
                user_country=eff_creator,
                creator_country=eff_creator,
                audience_country=eff_audience,
            )
            clip_detail = self.review.get_clip_detail(target_clip_id)
            produced.append(
                {
                    "clip_id": clip_detail["id"],
                    "title": clip_detail["title"],
                    "render_quality": clip_detail["render_quality"],
                    "layout_used": render_info.get("layout_used"),
                    "duration_sec": render_info["duration_sec"],
                    "processing_time_sec": clip_detail.get("processing_time_sec", 0.0),
                    "compliance_status": validation["compliance_status"],
                    "review_status": clip_detail["review_status"],
                    "reused_on_retry": reused_rendered,
                }
            )

        if progress_cb:
            progress_cb(100.0, "step12_inbox_ready_for_human_review")

        return {
            "source_id": source_id,
            "campaign_id": campaign_id,
            "analysis_method": analysis_method,
            "preview_quality": eff_quality,
            "clips_produced": len(produced),
            "clip_ids": [p["clip_id"] for p in produced],
            "clips": produced,
            "completed_clips": completed_clips,
            "selected_moment_ids": [int(m["id"]) for m in selected_moments],
            "requires_human_approval": True,
        }

    def execute_batch_clip_action(
        self,
        *,
        clip_ids: list[int],
        action: str,
        template_id: int | None = None,
        approved_by: str = "creator",
        review_notes: str = "",
        rejection_reason: str = "",
        attestations: dict[str, bool] | None = None,
    ) -> dict[str, Any]:
        eff_creator = self.settings.effective_creator_country()
        eff_audience = self.settings.audience_country
        results: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0

        for cid in clip_ids:
            try:
                if action == "apply_template":
                    if template_id is None:
                        raise ValueError("template_id is required for apply_template batch action.")
                    updated = self.review.update_clip(cid, {"template_id": int(template_id)})
                    results.append({"clip_id": cid, "ok": True, "template_id": updated["template_id"], "render_status": updated["render_status"]})
                elif action == "render_final":
                    res = self.editor.render_clip(cid, quality="final")
                    val = self.review.validate_compliance(
                        cid,
                        user_country=eff_creator,
                        creator_country=eff_creator,
                        audience_country=eff_audience,
                    )
                    results.append({"clip_id": cid, "ok": True, "render_quality": "final", "compliance_status": val["compliance_status"], "width": res["width"]})
                elif action == "validate":
                    val = self.review.validate_compliance(
                        cid,
                        user_country=eff_creator,
                        creator_country=eff_creator,
                        audience_country=eff_audience,
                    )
                    results.append({"clip_id": cid, "ok": val["passed"], "compliance_status": val["compliance_status"], "checks": val["checks"]})
                    if not val["passed"]:
                        failed += 1
                        continue
                elif action == "approve":
                    app = self.review.approve_clip(
                        cid,
                        approved_by=approved_by,
                        review_notes=review_notes,
                        user_country=eff_creator,
                        creator_country=eff_creator,
                        audience_country=eff_audience,
                        attestations=attestations,
                    )
                    results.append({"clip_id": cid, "ok": True, "review_status": app["review_status"]})
                elif action == "reject":
                    rej = self.review.reject_clip(cid, review_notes=review_notes, rejection_reason=rejection_reason)
                    results.append({"clip_id": cid, "ok": True, "review_status": rej["review_status"]})
                elif action == "prepare_submissions":
                    with self.db.session() as session:
                        clip_obj = self.distribution._assert_clip_publish_ready(session, cid)
                        camp_id = clip_obj.campaign_id
                    bundle = self.review.export_metadata_bundle(cid)
                    sub = None
                    if camp_id is not None:
                        sub = self.distribution.create_or_update_submission(
                            clip_id=cid,
                            campaign_id=camp_id,
                            status="pending_manual_submit",
                            submission_notes="Prepared ZIP bundle & submission checklist via Batch Autopilot.",
                        )
                    results.append({
                        "clip_id": cid,
                        "ok": True,
                        "bundle_zip_path": bundle["bundle_zip_path"],
                        "submission_id": sub["id"] if sub else None,
                    })
                else:
                    raise ValueError(f"Unsupported batch action '{action}'.")
                succeeded += 1
            except Exception as exc:
                failed += 1
                results.append({"clip_id": cid, "ok": False, "error": str(exc)})

        return {
            "action": action,
            "requested": len(clip_ids),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }
