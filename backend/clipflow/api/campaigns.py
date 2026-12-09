from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import (
    CampaignAssistedImportRequest,
    CampaignCreateRequest,
    CampaignFeedSyncRequest,
    CampaignUpdateRequest,
    CampaignUrlImportRequest,
    OpenMarketIndexSyncRequest,
)
from clipflow.container import AppContainer

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


@router.get("")
def list_campaigns(
    include_inactive: bool = True,
    ctx: AppContainer = Depends(get_ctx),
):
    return ctx.campaigns.list_campaigns(
        user_country=ctx.settings.effective_creator_country(),
        include_inactive=include_inactive,
        creator_country=ctx.settings.effective_creator_country(),
        audience_country=ctx.settings.audience_country,
    )


@router.post("", status_code=201)
def create_campaign(req: CampaignCreateRequest, ctx: AppContainer = Depends(get_ctx)):
    return ctx.campaigns.create_campaign(
        req.model_dump(),
        user_country=ctx.settings.effective_creator_country(),
        creator_country=ctx.settings.effective_creator_country(),
        audience_country=ctx.settings.audience_country,
    )


@router.get("/opportunities")
def list_daily_opportunities(
    eligible_only: bool = True,
    min_rev_per_hour: float = 0.0,
    platform: str | None = None,
    marketplace: str | None = None,
    max_difficulty: str | None = None,
    content_category: str | None = None,
    hide_unverified: bool = False,
    search: str | None = None,
    ctx: AppContainer = Depends(get_ctx),
):
    return ctx.campaigns.get_daily_opportunities(
        creator_country=ctx.settings.effective_creator_country(),
        audience_country=ctx.settings.audience_country,
        eligible_only=eligible_only,
        min_rev_per_hour=min_rev_per_hour,
        platform=platform,
        marketplace=marketplace,
        max_difficulty=max_difficulty,
        content_category=content_category,
        hide_unverified=hide_unverified,
        search=search,
    )


@router.get("/{campaign_id}")
def get_campaign(campaign_id: int, ctx: AppContainer = Depends(get_ctx)):
    item = ctx.campaigns.get_campaign(
        campaign_id,
        user_country=ctx.settings.effective_creator_country(),
        creator_country=ctx.settings.effective_creator_country(),
        audience_country=ctx.settings.audience_country,
    )
    if not item:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return item


@router.patch("/{campaign_id}")
def update_campaign(campaign_id: int, req: CampaignUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.campaigns.update_campaign(
            campaign_id,
            req.model_dump(exclude_unset=True),
            user_country=ctx.settings.effective_creator_country(),
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        ctx.campaigns.delete_campaign(campaign_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/import-url", status_code=201)
def import_campaign_url(req: CampaignUrlImportRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.campaigns.import_from_url(
            req.url,
            user_country=ctx.settings.effective_creator_country(),
            overrides=req.overrides,
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/import-assisted", status_code=201)
def import_campaign_assisted(req: CampaignAssistedImportRequest, ctx: AppContainer = Depends(get_ctx)):
    return ctx.campaigns.import_assisted(
        req.brief_text,
        marketplace_name=req.marketplace_name,
        campaign_url=req.campaign_url,
        title=req.title,
        brand_name=req.brand_name,
        overrides=req.overrides,
        user_country=ctx.settings.effective_creator_country(),
        creator_country=ctx.settings.effective_creator_country(),
        audience_country=ctx.settings.audience_country,
    )


@router.post("/sync-open-index")
def sync_open_market_index(req: OpenMarketIndexSyncRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.campaigns.sync_open_market_index(
            items=req.items,
            index_url=req.index_url,
            marketplace_filter=req.marketplace_filter,
            max_items=req.max_items,
            hydrate_official_pages=req.hydrate_official_pages,
            user_country=ctx.settings.effective_creator_country(),
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/sync-feed")
def sync_campaign_feed(req: CampaignFeedSyncRequest, ctx: AppContainer = Depends(get_ctx)):
    if req.async_job:
        job = ctx.queue.enqueue(
            "sync_campaign_feed",
            target_type="campaign_feed",
            payload={"feed_url": req.feed_url, "items": req.items},
            deduplicate=False,
        )
        return {"queued": True, "job_id": job.id}
    try:
        api_key = ctx.secrets.get_secret("campaign_feed_api_key")
        return ctx.campaigns.sync_from_feed(
            items=req.items,
            feed_url=req.feed_url,
            api_key=api_key,
            user_country=ctx.settings.effective_creator_country(),
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
