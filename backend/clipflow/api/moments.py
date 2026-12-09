from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.container import AppContainer
from clipflow.db.models import MomentCandidate

router = APIRouter(prefix="/api/moments", tags=["moments"])


@router.get("")
def list_moments(
    source_id: int | None = None,
    campaign_id: int | None = None,
    ctx: AppContainer = Depends(get_ctx),
):
    return ctx.moments.list_moments(source_id=source_id, campaign_id=campaign_id)


@router.patch("/{moment_id}/status")
def update_moment_status(moment_id: int, status: str, ctx: AppContainer = Depends(get_ctx)):
    if status not in ("candidate", "selected", "rejected"):
        raise HTTPException(status_code=400, detail="Invalid moment status.")
    with ctx.db.session() as session:
        m = session.get(MomentCandidate, moment_id)
        if not m:
            raise HTTPException(status_code=404, detail="Moment candidate not found")
        m.status = status
        session.flush()
        return ctx.moments.serialize_moment(m)
