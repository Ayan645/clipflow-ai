from __future__ import annotations

import logging
from typing import Any, Callable

from sqlalchemy import select

from clipflow.config import Settings
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, Clip, SourceMedia
from clipflow.services.campaigns import evaluate_campaign_metrics
from clipflow.services.distribution import DistributionService
from clipflow.services.editor import EditorService
from clipflow.services.ingestion import IngestionService
from clipflow.services.moments import MomentDetectionService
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
        use_gemini: bool = True,
        social_account_label: str = "primary_account",
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        eff_creator = self.settings.effective_creator_country()
        eff_audience = self.settings.audience_country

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
            t_status = src.transcription_status

        # Step 2: Audio extraction + transcript generation (reuses cached WAV/JSON cleanly)
        if progress_cb:
            progress_cb(18.0, "step2_transcribing_audio")
        if t_status != "completed":
            self.transcription.transcribe_source(source_id, language_hint=language_hint)

        # Steps 3-4: Full-video highlight detection + ranking
        if progress_cb:
            progress_cb(38.0, "step3_4_analyzing_full_video_moments")
        eff_top_n = max(1, min(8, int(top_n)))
        det = self.moments.detect_moments(
            source_id,
            campaign_id=campaign_id,
            max_candidates=max(eff_top_n * 2, 6),
            use_gemini=use_gemini,
        )
        all_moments = self.moments.list_moments(source_id=source_id, campaign_id=campaign_id)
        if not all_moments:
            # Fallback if campaign filter yielded no campaign-tagged rows yet
            all_moments = self.moments.list_moments(source_id=source_id)
        selected_moments = all_moments[:eff_top_n]
        if not selected_moments:
            raise ValueError("No clip-worthy speech moments found in source.")

        # Steps 5-11: Create clips, reframe speakers, add captions & overlays, render previews, validate rules
        eff_quality = "final" if preview_quality == "final" else "draft"
        produced: list[dict[str, Any]] = []
        total = len(selected_moments)

        for idx, moment in enumerate(selected_moments):
            base_pct = 50.0 + (45.0 * (idx / max(1, total)))
            if progress_cb:
                progress_cb(round(base_pct, 1), f"step5_11_producing_clip_{idx+1}_of_{total}")

            clip = self.editor.create_clip_from_moment(
                source_id=source_id,
                moment_id=int(moment["id"]),
                campaign_id=campaign_id,
                template_id=template_id,
                render_quality=eff_quality,
                social_account_label=social_account_label,
            )
            render_info = self.editor.render_clip(int(clip["id"]), quality=eff_quality)
            validation = self.review.validate_compliance(
                int(clip["id"]),
                user_country=eff_creator,
                creator_country=eff_creator,
                audience_country=eff_audience,
            )
            clip_detail = self.review.get_clip_detail(int(clip["id"]))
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
                }
            )

        if progress_cb:
            progress_cb(100.0, "step12_inbox_ready_for_human_review")

        return {
            "source_id": source_id,
            "campaign_id": campaign_id,
            "analysis_method": det.get("analysis_method"),
            "preview_quality": eff_quality,
            "clips_produced": len(produced),
            "clip_ids": [p["clip_id"] for p in produced],
            "clips": produced,
            "requires_human_approval": True,
        }

    def execute_batch_clip_action(
        self,
        *,
        clip_ids: list[int],
        action: str,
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
                if action == "render_final":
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
                        clip_obj = session.get(Clip, cid)
                        if not clip_obj:
                            raise KeyError(f"Clip {cid} not found.")
                        if clip_obj.review_status != "approved":
                            raise ValueError("Clip must be explicitly approved before preparing submission materials.")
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
