from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.container import AppContainer
from clipflow.db.models import BackgroundJob

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _serialize_job(job: BackgroundJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "job_type": job.job_type,
        "target_type": job.target_type,
        "target_id": job.target_id,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "retry_after": job.retry_after.isoformat() if job.retry_after else None,
        "progress_pct": job.progress_pct,
        "stage": job.stage,
        "result": json.loads(job.result_json) if job.result_json else None,
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


@router.get("")
def list_jobs(status: str | None = None, limit: int = 100, ctx: AppContainer = Depends(get_ctx)):
    return [_serialize_job(j) for j in ctx.queue.list_jobs(status=status, limit=limit)]


@router.get("/{job_id}")
def get_job(job_id: int, ctx: AppContainer = Depends(get_ctx)):
    job = ctx.queue.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _serialize_job(job)


@router.post("/{job_id}/retry")
def retry_job(job_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return _serialize_job(ctx.queue.retry_job(job_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{job_id}/cancel")
def cancel_job(job_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return _serialize_job(ctx.queue.cancel_job(job_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
