from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import (
    DistributionCreateRequest,
    DistributionRecordUrlRequest,
    SubmissionUpsertRequest,
)
from clipflow.container import AppContainer

router = APIRouter(prefix="/api/distribution", tags=["distribution"])


@router.get("/jobs")
def list_distribution_jobs(clip_id: int | None = None, ctx: AppContainer = Depends(get_ctx)):
    return ctx.distribution.list_distribution_jobs(clip_id=clip_id)


@router.post("/jobs", status_code=201)
def create_distribution_job(req: DistributionCreateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.distribution.create_distribution_job(
            clip_id=req.clip_id,
            platform=req.platform,
            mode=req.mode,
            scheduled_for=req.scheduled_for,
            privacy_status=req.privacy_status,
            public_video_url=req.public_video_url,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/jobs/{dist_job_id}/execute")
def execute_distribution_job(
    dist_job_id: int,
    public_video_url: str | None = None,
    async_job: bool = False,
    ctx: AppContainer = Depends(get_ctx),
):
    if async_job:
        job = ctx.queue.enqueue(
            "publish_clip",
            target_type="distribution_job",
            target_id=dist_job_id,
            payload={"distribution_job_id": dist_job_id, "public_video_url": public_video_url},
            deduplicate=True,
            max_attempts=1,
        )
        return {"queued": True, "job_id": job.id}
    try:
        return ctx.distribution.execute_distribution_job(dist_job_id, public_video_url=public_video_url)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/jobs/{dist_job_id}/record-url")
def record_published_url(
    dist_job_id: int,
    req: DistributionRecordUrlRequest,
    ctx: AppContainer = Depends(get_ctx),
):
    try:
        return ctx.distribution.record_manual_published_url(dist_job_id, req.published_url)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/submissions")
def list_submissions(
    campaign_id: int | None = None,
    status: str | None = None,
    ctx: AppContainer = Depends(get_ctx),
):
    return ctx.distribution.list_submissions(campaign_id=campaign_id, status=status)


@router.post("/submissions", status_code=201)
def create_submission(req: SubmissionUpsertRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.distribution.create_or_update_submission(
            clip_id=req.clip_id,
            campaign_id=req.campaign_id,
            published_url=req.published_url,
            status=req.status,
            external_submission_id=req.external_submission_id,
            submission_notes=req.submission_notes,
            rejection_reason=req.rejection_reason,
            checklist=req.checklist,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/submissions/{submission_id}")
def update_submission(
    submission_id: int,
    req: SubmissionUpsertRequest,
    ctx: AppContainer = Depends(get_ctx),
):
    try:
        return ctx.distribution.create_or_update_submission(
            submission_id=submission_id,
            published_url=req.published_url,
            status=req.status,
            external_submission_id=req.external_submission_id,
            submission_notes=req.submission_notes,
            rejection_reason=req.rejection_reason,
            checklist=req.checklist,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
