from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import EarningsUpdateRequest, PerformanceRecordRequest
from clipflow.container import AppContainer

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary")
def get_analytics_summary(ctx: AppContainer = Depends(get_ctx)):
    return ctx.analytics.get_summary()


@router.post("/performance", status_code=201)
def record_performance(req: PerformanceRecordRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.analytics.record_performance(
            clip_id=req.clip_id,
            platform=req.platform,
            raw_views=req.raw_views,
            eligible_views=req.eligible_views,
            likes=req.likes,
            comments=req.comments,
            shares=req.shares,
            avg_watch_pct=req.avg_watch_pct,
            avg_watch_duration_sec=req.avg_watch_duration_sec,
            social_account_label=req.social_account_label,
            source_method=req.source_method,
            notes=req.notes,
            creator_hours_override=req.creator_hours_override,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/earnings/{clip_id}")
def update_earnings(clip_id: int, req: EarningsUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.analytics.update_earnings_payout(
            clip_id,
            approved_usd=req.approved_usd,
            paid_usd=req.paid_usd,
            payout_status=req.payout_status,
            creator_hours_spent=req.creator_hours_spent,
            notes=req.notes,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/apply-feedback")
def apply_observed_feedback(ctx: AppContainer = Depends(get_ctx)):
    return ctx.analytics.apply_observed_learning()


@router.post("/clips/{clip_id}/sync-youtube")
def sync_youtube_clip_stats(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.analytics.sync_youtube_stats(clip_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
