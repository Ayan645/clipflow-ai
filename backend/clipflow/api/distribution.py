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


@router.get("/account-status")
def get_social_account_status(ctx: AppContainer = Depends(get_ctx)):
    """Honest verification status for social publishing credentials (never fakes connected status)."""
    vault_raw = ctx.secrets.list_status()
    vault = {item["key"]: item for item in vault_raw if isinstance(item, dict) and "key" in item}
    def _platform_state(platform: str, keys: tuple[str, ...]) -> dict[str, object]:
        configured = [k for k in keys if bool(vault.get(k, {}).get("configured"))]
        missing = [k for k in keys if not bool(vault.get(k, {}).get("configured"))]
        return {
            "platform": platform,
            "connected": len(missing) == 0,
            "configured_keys": configured,
            "missing_keys": missing,
            "manual_export_ready": True,
        }

    return {
        "platforms": [
            _platform_state("youtube_shorts", ("youtube_access_token",)),
            _platform_state("tiktok", ("tiktok_access_token",)),
            _platform_state("instagram_reels", ("instagram_access_token", "instagram_ig_user_id")),
        ]
    }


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
