from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import ReferenceAnalyzeRequest, TemplateCreateRequest, TemplateUpdateRequest
from clipflow.container import AppContainer
from clipflow.core.reference_dna import analyze_reference_video
from clipflow.services.ingestion import verify_source_file

router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.post("/analyze-reference")
def analyze_reference_style(req: ReferenceAnalyzeRequest, ctx: AppContainer = Depends(get_ctx)):
    target_path: Path | None = None
    if req.source_id is not None:
        with ctx.db.session() as session:
            from clipflow.db.models import SourceMedia
            src = session.get(SourceMedia, req.source_id)
            if not src:
                raise HTTPException(status_code=404, detail="Source not found")
            target_path = verify_source_file(src)
    elif req.file_path:
        target_path = Path(req.file_path)
    else:
        raise HTTPException(status_code=400, detail="Provide either source_id or file_path.")

    try:
        dna = analyze_reference_video(
            target_path,
            hardware_profile=ctx.settings.hardware_profile,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    saved_tpl = None
    if req.save_as_template_name and req.save_as_template_name.strip():
        patch = dna["recommended_clipflow_settings"]
        saved_tpl = ctx.editor.create_template(
            {
                "name": req.save_as_template_name.strip(),
                "description": f"Style DNA extracted from {dna['source_name']} ({dna['style_dna']['shot_duration_distribution']})",
                "preset_category": "podcast" if patch["crop_mode"] == "auto_podcast_director" else "custom",
                "framing_mode": patch["crop_mode"],
                "subtitle_style": patch["subtitle_style"],
                "font_family": patch["font_family"],
                "secondary_font_family": patch["secondary_font_family"],
                "font_weight": patch["font_weight"],
                "subtitle_font_size": patch["subtitle_font_size"],
                "subtitle_position_y_pct": patch["subtitle_position_y_pct"],
                "subtitle_enabled": patch["subtitle_enabled"],
                "max_words_per_line": 1 if patch["caption_mode"] == "single_word" else 4,
                "effects": patch["effects"],
            }
        )
    return {"analysis": dna, "saved_template": saved_tpl}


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
