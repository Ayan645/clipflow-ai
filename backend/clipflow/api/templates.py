from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import TemplateCreateRequest, TemplateUpdateRequest
from clipflow.container import AppContainer

router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.get("")
def list_templates(ctx: AppContainer = Depends(get_ctx)):
    return ctx.editor.list_templates()


@router.post("", status_code=201)
def create_template(req: TemplateCreateRequest, ctx: AppContainer = Depends(get_ctx)):
    return ctx.editor.create_template(req.model_dump())


@router.patch("/{template_id}")
def update_template(template_id: int, req: TemplateUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.editor.update_template(template_id, req.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/{template_id}", status_code=204)
def delete_template(template_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        ctx.editor.delete_template(template_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
