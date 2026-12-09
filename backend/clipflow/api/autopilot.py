from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import AutopilotProduceRequest
from clipflow.container import AppContainer

router = APIRouter(prefix="/api/autopilot", tags=["autopilot"])


@router.post("/produce")
def run_autopilot_production(req: AutopilotProduceRequest, ctx: AppContainer = Depends(get_ctx)):
    payload = req.model_dump()
    if req.async_job:
        job = ctx.queue.enqueue(
            "autopilot_produce",
            target_type="source" if req.source_id else "campaign",
            target_id=req.source_id or req.campaign_id,
            payload=payload,
            deduplicate=False,
        )
        return {"queued": True, "job_id": job.id}

    try:
        with ctx.processing_slots:
            return ctx.autopilot.run_production_pipeline(
                campaign_id=req.campaign_id,
                source_id=req.source_id,
                file_path=req.file_path,
                source_url=req.source_url,
                permission_verified=req.permission_verified,
                rights_holder=req.rights_holder,
                license_reference=req.license_reference,
                language_hint=req.language_hint,
                template_id=req.template_id,
                top_n=req.top_n,
                preview_quality=req.preview_quality,
                use_gemini=req.use_gemini,
                social_account_label=req.social_account_label,
            )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
