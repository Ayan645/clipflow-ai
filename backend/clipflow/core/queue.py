from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import threading
import traceback
from typing import Any, Callable

from sqlalchemy import asc, or_, select

from clipflow.db.database import DatabaseManager
from clipflow.db.models import BackgroundJob

logger = logging.getLogger("clipflow.queue")

JobHandler = Callable[[int, dict[str, Any], Callable[[float, str], None]], dict[str, Any]]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class JobQueue:
    """SQLite-backed reliable background processing queue with retries, backoff, and crash recovery."""

    def __init__(
        self,
        db: DatabaseManager,
        max_workers: int = 1,
        periodic_tick: Callable[[], None] | None = None,
    ) -> None:
        self.db = db
        self.max_workers = max(1, max_workers)
        self._periodic_tick = periodic_tick
        self._handlers: dict[str, JobHandler] = {}
        self._wakeup = threading.Event()
        self._stop = threading.Event()
        self._claim_lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    def register_handler(self, job_type: str, handler: JobHandler) -> None:
        self._handlers[job_type] = handler

    def recover_stale_jobs(self) -> int:
        """Reset any jobs interrupted mid-flight by a previous unclean shutdown."""
        recovered = 0
        with self.db.session() as session:
            stale = session.scalars(
                select(BackgroundJob).where(BackgroundJob.status == "running")
            ).all()
            for job in stale:
                recovered += 1
                if job.attempts < job.max_attempts:
                    job.status = "queued"
                    job.retry_after = None
                    job.stage = "recovered_after_restart"
                    job.error_message = "Recovered from interrupted worker process."
                else:
                    job.status = "dead_letter"
                    job.stage = "max_attempts_exhausted"
                    job.error_message = "Interrupted after reaching max retry attempts."
                    job.completed_at = _utcnow()
        if recovered:
            logger.warning("Recovered %d stale running job(s) on startup.", recovered)
        return recovered

    def start(self) -> None:
        self.recover_stale_jobs()
        self._stop.clear()
        for idx in range(self.max_workers):
            t = threading.Thread(
                target=self._worker_loop,
                name=f"clipflow-worker-{idx}",
                daemon=True,
            )
            t.start()
            self._threads.append(t)
        logger.info("Started JobQueue with %d worker(s).", len(self._threads))

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        self._wakeup.set()
        for t in self._threads:
            t.join(timeout=timeout)
        self._threads.clear()

    def enqueue(
        self,
        job_type: str,
        target_type: str = "",
        target_id: int | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 3,
        deduplicate: bool = True,
    ) -> BackgroundJob:
        with self.db.session(immediate=True) as session:
            if deduplicate and target_id is not None:
                existing = session.scalar(
                    select(BackgroundJob)
                    .where(
                        BackgroundJob.job_type == job_type,
                        BackgroundJob.target_type == target_type,
                        BackgroundJob.target_id == target_id,
                        BackgroundJob.status.in_(["queued", "running"]),
                    )
                    .order_by(asc(BackgroundJob.id))
                )
                if existing is not None:
                    return existing

            job = BackgroundJob(
                job_type=job_type,
                target_type=target_type,
                target_id=target_id,
                payload_json=json.dumps(payload or {}),
                status="queued",
                attempts=0,
                max_attempts=max(1, max_attempts),
                progress_pct=0.0,
                stage="queued",
            )
            session.add(job)
            session.flush()
            session.refresh(job)
            job_id = job.id
        logger.info("Enqueued job #%d (%s target=%s:%s)", job_id, job_type, target_type, target_id)
        self._wakeup.set()
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: int) -> BackgroundJob | None:
        with self.db.session() as session:
            return session.get(BackgroundJob, job_id)

    def list_jobs(self, status: str | None = None, limit: int = 100) -> list[BackgroundJob]:
        with self.db.session() as session:
            stmt = select(BackgroundJob).order_by(BackgroundJob.id.desc()).limit(limit)
            if status:
                stmt = stmt.where(BackgroundJob.status == status)
            return list(session.scalars(stmt).all())

    def retry_job(self, job_id: int) -> BackgroundJob:
        with self.db.session() as session:
            job = session.get(BackgroundJob, job_id)
            if job is None:
                raise KeyError(f"Job {job_id} not found.")
            if job.status == "completed" and job.job_type == "publish_clip":
                raise ValueError("Publication already executed. Check its distribution status.")
            if job.status == "running":
                raise ValueError("Cannot retry a job that is currently running.")
            job.status = "queued"
            job.retry_after = None
            job.error_message = None
            job.error_traceback = None
            job.progress_pct = 0.0
            job.stage = "requeued"
            if job.attempts >= job.max_attempts:
                job.max_attempts = job.attempts + 1
            session.flush()
        self._wakeup.set()
        return self.get_job(job_id)  # type: ignore[return-value]

    def cancel_job(self, job_id: int) -> BackgroundJob:
        with self.db.session() as session:
            job = session.get(BackgroundJob, job_id)
            if job is None:
                raise KeyError(f"Job {job_id} not found.")
            if job.status in ("completed", "cancelled"):
                return job
            if job.status == "running":
                raise ValueError("Cannot cancel an actively running job cleanly.")
            job.status = "cancelled"
            job.stage = "cancelled"
            job.completed_at = _utcnow()
        return self.get_job(job_id)  # type: ignore[return-value]

    def _claim_next_job(self) -> int | None:
        now = _utcnow()
        with self._claim_lock:
            with self.db.session(immediate=True) as session:
                candidates = session.scalars(
                    select(BackgroundJob)
                    .where(
                        BackgroundJob.status == "queued",
                        or_(
                            BackgroundJob.retry_after.is_(None),
                            BackgroundJob.retry_after <= now,
                        ),
                    )
                    .order_by(asc(BackgroundJob.id))
                    .limit(10)
                ).all()
                for job in candidates:
                    retry_after = _ensure_utc(job.retry_after)
                    if retry_after and retry_after > now:
                        continue
                    job.status = "running"
                    job.attempts += 1
                    job.started_at = now
                    job.stage = "starting"
                    job.progress_pct = 1.0
                    session.flush()
                    return job.id
        return None

    def _update_progress(self, job_id: int, pct: float, stage: str) -> None:
        clamped = max(0.0, min(100.0, float(pct)))
        with self.db.session() as session:
            job = session.get(BackgroundJob, job_id)
            if job is not None and job.status == "running":
                job.progress_pct = clamped
                job.stage = stage[:120]

    def run_pending_once(self) -> bool:
        """Execute at most one ready queued job synchronously. Useful for tests & CLI."""
        job_id = self._claim_next_job()
        if job_id is None:
            return False

        job = self.get_job(job_id)
        assert job is not None
        handler = self._handlers.get(job.job_type)
        if handler is None:
            with self.db.session() as session:
                db_job = session.get(BackgroundJob, job_id)
                if db_job:
                    db_job.status = "dead_letter"
                    db_job.stage = "missing_handler"
                    db_job.error_message = f"No handler registered for job type '{job.job_type}'."
                    db_job.completed_at = _utcnow()
            return True

        logger.info("Running job #%d (%s, attempt %d/%d)", job_id, job.job_type, job.attempts, job.max_attempts)
        try:
            payload = json.loads(job.payload_json or "{}")
            result = handler(job_id, payload, lambda pct, stage: self._update_progress(job_id, pct, stage))
            with self.db.session() as session:
                db_job = session.get(BackgroundJob, job_id)
                if db_job:
                    db_job.status = "completed"
                    db_job.progress_pct = 100.0
                    db_job.stage = "completed"
                    db_job.result_json = json.dumps(result or {})
                    db_job.error_message = None
                    db_job.error_traceback = None
                    db_job.completed_at = _utcnow()
            logger.info("Completed job #%d (%s)", job_id, job.job_type)
        except Exception as exc:
            tb = traceback.format_exc()
            logger.exception("Job #%d (%s) failed: %s", job_id, job.job_type, exc)
            with self.db.session() as session:
                db_job = session.get(BackgroundJob, job_id)
                if db_job:
                    db_job.error_message = str(exc)
                    db_job.error_traceback = tb
                    if db_job.attempts < db_job.max_attempts:
                        backoff_sec = min(300, 5 * (2 ** max(0, db_job.attempts - 1)))
                        db_job.status = "queued"
                        db_job.retry_after = _utcnow() + timedelta(seconds=backoff_sec)
                        db_job.stage = f"retry_scheduled_{backoff_sec}s"
                    else:
                        db_job.status = "dead_letter"
                        db_job.stage = "failed_max_attempts"
                        db_job.completed_at = _utcnow()
        return True

    def _worker_loop(self) -> None:
        last_tick = 0.0
        while not self._stop.is_set():
            try:
                ran = self.run_pending_once()
            except Exception:
                logger.exception("Queue unavailable. Retrying after a short delay.")
                self._stop.wait(1.5)
                continue
            if ran:
                continue

            # Run periodic scheduled distribution check roughly every 15s
            import time
            t_now = time.monotonic()
            if self._periodic_tick and (t_now - last_tick >= 15.0):
                last_tick = t_now
                try:
                    self._periodic_tick()
                except Exception as exc:
                    logger.exception("Periodic scheduler tick failed: %s", exc)

            self._wakeup.wait(timeout=1.5)
            self._wakeup.clear()
