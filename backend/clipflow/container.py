from __future__ import annotations

import logging
from threading import BoundedSemaphore
from filelock import FileLock, Timeout
from sqlalchemy import update
from clipflow.db.models import Clip, DistributionJob
from typing import Any

from clipflow.config import Settings, get_settings
from clipflow.core.hardware import detect_hardware
from clipflow.core.logging_setup import configure_logging
from clipflow.core.maintenance import cleanup_stale_staging_files, enforce_cache_quota
from clipflow.core.queue import JobQueue
from clipflow.core.secrets import SecretStore
from clipflow.db.database import DatabaseManager
from clipflow.services.analytics import AnalyticsService
from clipflow.services.autopilot import AutopilotService
from clipflow.services.campaigns import CampaignService
from clipflow.services.distribution import DistributionService
from clipflow.services.editor import EditorService
from clipflow.services.ingestion import IngestionService
from clipflow.services.moments import MomentDetectionService
from clipflow.services.nl_editor import NaturalLanguageEditorService
from clipflow.services.qc import ClipsQCService
from clipflow.services.review import ReviewService
from clipflow.services.transcription import TranscriptionService

logger = logging.getLogger("clipflow.container")


class AppContainer:
    """Wires all ClipFlow AI services, SQLite DB, secret vault, and background worker."""

    def __init__(self, settings: Settings | None = None, *, use_keyring: bool = True) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_directories()
        self.log_ring = configure_logging(self.settings.logs_dir, self.settings.log_level)

        self.db = DatabaseManager(self.settings.db_path)
        self.db.init_db()

        self.secrets = SecretStore(
            vault_file=self.settings.vault_file,
            key_file=self.settings.vault_key_file,
            use_keyring=use_keyring,
        )

        self.campaigns = CampaignService(self.db, self.settings.authenticated_feed_url)
        self.ingestion = IngestionService(self.db, self.settings)
        self.transcription = TranscriptionService(self.db, self.settings)
        self.moments = MomentDetectionService(self.db, self.settings, self.secrets)
        self.editor = EditorService(self.db, self.settings)
        self.qc = ClipsQCService(self.db, self.settings)
        self.review = ReviewService(self.db, self.settings)
        self.nl_editor = NaturalLanguageEditorService(self.db, self.settings, self.review)
        self.distribution = DistributionService(self.db, self.settings, self.secrets, self.review)
        self.analytics = AnalyticsService(self.db, self.secrets)
        self.autopilot = AutopilotService(
            self.db,
            self.settings,
            self.ingestion,
            self.transcription,
            self.moments,
            self.editor,
            self.review,
            self.distribution,
        )

        caps = detect_hardware(self.settings.hardware_profile)
        effective_workers = min(self.settings.max_concurrent_jobs, caps.recommended_max_concurrent_jobs)
        self.processing_slots = BoundedSemaphore(max(1, effective_workers))
        self._worker_lock = FileLock(str(self.settings.resolved_data_dir() / ".worker.lock"), thread_local=False)
        self._maintenance_counter = 0

        def _periodic_maintenance() -> int:
            processed = self.distribution.process_due_scheduled_jobs()
            self._maintenance_counter += 1
            if self._maintenance_counter % 60 == 0:
                cleanup_stale_staging_files(self.settings, max_age_sec=3600.0)
                enforce_cache_quota(self.settings)
            return processed

        self.queue = JobQueue(
            self.db,
            max_workers=max(1, effective_workers),
            periodic_tick=_periodic_maintenance,
        )
        self._register_job_handlers()

    def _register_job_handlers(self) -> None:
        def _handle_transcribe(_job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            return self.transcription.transcribe_source(
                int(payload["source_id"]),
                force=bool(payload.get("force", False)),
                language_hint=payload.get("language_hint"),
                progress_cb=cb,
            )

        def _handle_detect_moments(_job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            return self.moments.detect_moments(
                int(payload["source_id"]),
                campaign_id=payload.get("campaign_id"),
                min_duration_sec=payload.get("min_duration_sec"),
                max_duration_sec=payload.get("max_duration_sec"),
                max_candidates=int(payload.get("max_candidates", 8)),
                use_gemini=bool(payload.get("use_gemini", False)),
                progress_cb=cb,
            )

        def _handle_render_clip(_job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            return self.editor.render_clip(
                int(payload["clip_id"]),
                quality=str(payload.get("quality", "final")),
                progress_cb=cb,
            )

        def _handle_publish_clip(_job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            cb(20.0, "publishing_clip")
            res = self.distribution.execute_distribution_job(
                int(payload["distribution_job_id"]),
                public_video_url=payload.get("public_video_url"),
            )
            if res.get("status") == "failed":
                raise RuntimeError(res.get("error_message") or "Distribution failed. Check the distribution job.")
            cb(100.0, res.get("status", "done"))
            return res

        def _handle_sync_feed(_job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            cb(25.0, "fetching_campaign_feed")
            api_key = self.secrets.get_secret("campaign_feed_api_key")
            res = self.campaigns.sync_from_feed(
                feed_url=payload.get("feed_url"),
                items=payload.get("items"),
                api_key=api_key,
                user_country=self.settings.effective_creator_country(),
                creator_country=self.settings.effective_creator_country(),
                audience_country=self.settings.audience_country,
            )
            cb(100.0, "feed_synced")
            return res

        def bounded(handler):
            def run(job_id, payload, cb):
                with self.processing_slots:
                    return handler(job_id, payload, cb)
            return run

        def _handle_autopilot_produce(job_id: int, payload: dict[str, Any], cb) -> dict[str, Any]:
            return self.autopilot.run_production_pipeline(
                campaign_id=payload.get("campaign_id"),
                source_id=payload.get("source_id"),
                file_path=payload.get("file_path"),
                source_url=payload.get("source_url"),
                permission_verified=bool(payload.get("permission_verified", False)),
                rights_holder=str(payload.get("rights_holder") or ""),
                license_reference=str(payload.get("license_reference") or ""),
                language_hint=payload.get("language_hint"),
                template_id=payload.get("template_id"),
                top_n=int(payload.get("top_n", 3)),
                preview_quality=str(payload.get("preview_quality") or "draft"),
                use_gemini=bool(payload.get("use_gemini", False)),
                social_account_label=str(payload.get("social_account_label") or "primary_account"),
                job_id=job_id,
                progress_cb=cb,
            )

        self.queue.register_handler("ingest_transcribe", bounded(_handle_transcribe))
        self.queue.register_handler("detect_moments", bounded(_handle_detect_moments))
        self.queue.register_handler("render_clip", bounded(_handle_render_clip))
        self.queue.register_handler("autopilot_produce", bounded(_handle_autopilot_produce))
        self.queue.register_handler("publish_clip", _handle_publish_clip)
        self.queue.register_handler("sync_campaign_feed", _handle_sync_feed)

    def start(self) -> None:
        try:
            self._worker_lock.acquire(timeout=0)
        except Timeout as exc:
            raise RuntimeError("Another ClipFlow worker owns this data directory. Use one server process.") from exc
        try:
            with self.db.session(immediate=True) as session:
                session.execute(update(Clip).where(Clip.render_status == "rendering").values(
                    render_status="failed", review_status="pending_review", approved_by=None,
                    approved_at=None, render_error="Render interrupted. Retry the render job.",
                ))
                session.execute(update(DistributionJob).where(DistributionJob.status == "publishing").values(
                    status="needs_confirmation", error_message="Execution interrupted. Check the platform before retrying.",
                ))
            # Clean orphaned `.clipflow-*` staging files and enforce configured cache size quota
            cleanup_stale_staging_files(self.settings)
            enforce_cache_quota(self.settings)
            self.queue.start()
        except BaseException:
            self._worker_lock.release()
            raise
        logger.info("ClipFlow AI container started (data_dir=%s)", self.settings.resolved_data_dir())

    def shutdown(self) -> None:
        self.queue.stop()
        self.db.dispose()
        self._worker_lock.release()
        logger.info("ClipFlow AI container shut down cleanly.")
