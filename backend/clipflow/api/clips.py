from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import (
    ClipApproveRequest,
    ClipBatchRequest,
    ClipCreateRequest,
    ClipPreviewFrameRequest,
    ClipRejectRequest,
    ClipUpdateRequest,
    NLCommandRequest,
)
from clipflow.container import AppContainer
from clipflow.db.models import Clip

router = APIRouter(prefix="/api/clips", tags=["clips"])


@router.get("")
def list_clips(
    review_status: str | None = None,
    campaign_id: int | None = None,
    ctx: AppContainer = Depends(get_ctx),
):
    return ctx.review.list_clips(review_status=review_status, campaign_id=campaign_id)


@router.post("", status_code=201)
def create_clip(req: ClipCreateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        clip = ctx.editor.create_clip_from_moment(
            source_id=req.source_id,
            moment_id=req.moment_id,
            campaign_id=req.campaign_id,
            template_id=req.template_id,
            title=req.title,
            trim_start_sec=req.trim_start_sec,
            trim_end_sec=req.trim_end_sec,
            platform_target=req.platform_target,
            render_quality=req.render_quality,
            broll_path=req.broll_path,
            broll_start_sec=req.broll_start_sec,
            broll_end_sec=req.broll_end_sec,
            social_account_label=req.social_account_label,
            hook_text=req.hook_text,
            hook_style=req.hook_style,
            hook_duration_sec=req.hook_duration_sec,
            style_overrides=req.style_overrides,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if req.auto_render:
        job = ctx.queue.enqueue(
            "render_clip",
            target_type="clip",
            target_id=clip["id"],
            payload={"clip_id": clip["id"], "quality": req.render_quality},
        )
        clip["render_job_id"] = job.id
    return clip


@router.get("/{clip_id}")
def get_clip(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.get_clip_detail(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{clip_id}/graphics-timeline")
def graphics_timeline(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.editor.graphics_timeline(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/{clip_id}/waveform")
def clip_waveform(clip_id: int, bins: int = 120, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.editor.get_clip_waveform(clip_id, bins=bins)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{clip_id}/qc")
def inspect_clip_qc(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.qc.inspect_clip(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{clip_id}/nl-edit")
def nl_edit_clip(clip_id: int, req: NLCommandRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.nl_editor.interpret_and_optionally_apply(clip_id, req.instruction, apply=req.apply)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{clip_id}/undo")
def undo_clip(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.undo_clip_edit(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{clip_id}/redo")
def redo_clip(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.redo_clip_edit(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/{clip_id}")
def update_clip(clip_id: int, req: ClipUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.update_clip(clip_id, req.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{clip_id}/render")
def render_clip(
    clip_id: int,
    async_job: bool = True,
    quality: str = "final",
    ctx: AppContainer = Depends(get_ctx),
):
    eff_quality = "draft" if quality == "draft" else "final"
    try:
        ctx.review.get_clip_detail(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if async_job:
        job = ctx.queue.enqueue(
            "render_clip",
            target_type="clip",
            target_id=clip_id,
            payload={"clip_id": clip_id, "quality": eff_quality},
            deduplicate=True,
        )
        return {"queued": True, "job_id": job.id, "quality": eff_quality}
    try:
        with ctx.processing_slots:
            return ctx.editor.render_clip(clip_id, quality=eff_quality)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{clip_id}/validate")
def validate_clip(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.validate_compliance(
            clip_id,
            user_country=ctx.settings.effective_creator_country(),
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{clip_id}/approve")
def approve_clip(clip_id: int, req: ClipApproveRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.approve_clip(
            clip_id,
            approved_by=req.approved_by,
            review_notes=req.review_notes,
            user_country=ctx.settings.effective_creator_country(),
            creator_country=ctx.settings.effective_creator_country(),
            audience_country=ctx.settings.audience_country,
            attestations=req.attestations,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{clip_id}/reject")
def reject_clip(clip_id: int, req: ClipRejectRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.reject_clip(
            clip_id,
            review_notes=req.review_notes,
            rejection_reason=req.rejection_reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/batch")
def batch_clip_action(req: ClipBatchRequest, ctx: AppContainer = Depends(get_ctx)):
    with ctx.processing_slots:
        return ctx.autopilot.execute_batch_clip_action(
            clip_ids=req.clip_ids,
            action=req.action,
            template_id=req.template_id,
            approved_by=req.approved_by,
            review_notes=req.review_notes,
            rejection_reason=req.rejection_reason,
            attestations=req.attestations,
        )


@router.post("/{clip_id}/preview-frame")
def preview_clip_frame(clip_id: int, req: ClipPreviewFrameRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        overrides = {
            k: v
            for k, v in {
                "subtitle_style": req.subtitle_style,
                "subtitle_font_size": req.subtitle_font_size,
                "subtitle_primary_color": req.subtitle_primary_color,
                "subtitle_highlight_color": req.subtitle_highlight_color,
                "subtitle_position_y_pct": req.subtitle_position_y_pct,
                "font_family": req.font_family,
                "secondary_font_family": req.secondary_font_family,
                "font_weight": req.font_weight,
                "letter_spacing": req.letter_spacing,
                "line_spacing": req.line_spacing,
                "subtitle_animation": req.subtitle_animation,
                "effects": req.effects,
            }.items()
            if v is not None
        }
        preview_film_burn = bool((req.effects or {}).get("film_burn_intensity", 0.0) > 0.0)
        jpg_bytes, preview_meta = ctx.editor.render_preview_frame_with_meta(
            clip_id,
            time_offset_sec=req.time_sec,
            template_id=req.template_id,
            subtitle_style=req.subtitle_style,
            hook_text=req.hook_text,
            hook_style=req.hook_style,
            hook_duration_sec=req.hook_duration_sec,
            style_overrides=overrides or None,
            preview_text=req.preview_text,
            preview_film_burn=preview_film_burn,
        )
        headers = {
            "X-ClipFlow-Graphics-Renderer": str(preview_meta.get("graphics_renderer") or "editorial"),
        }
        if preview_meta.get("graphics_warning"):
            headers["X-ClipFlow-Graphics-Warning"] = str(preview_meta["graphics_warning"])[:512]
        return Response(content=jpg_bytes, media_type="image/jpeg", headers=headers)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/{clip_id}/export")
def export_clip_bundle(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.review.export_metadata_bundle(clip_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/{clip_id}/export/{filename}")
def download_clip_export(clip_id: int, filename: str, ctx: AppContainer = Depends(get_ctx)):
    export_dir = (ctx.settings.exports_dir / f"clip_{clip_id}").resolve()
    target = (export_dir / filename).resolve()
    if export_dir not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Export file not found")
    return FileResponse(path=str(target), filename=target.name)


@router.get("/{clip_id}/video")
def stream_clip_video(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    with ctx.db.session() as session:
        clip = session.get(Clip, clip_id)
        if not clip or not clip.output_video_path:
            raise HTTPException(status_code=404, detail="Rendered clip video not found")
        path = Path(clip.output_video_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Rendered video file missing on disk")
    return FileResponse(path=str(path), media_type="video/mp4")


@router.get("/{clip_id}/thumbnail")
def get_clip_thumbnail(clip_id: int, ctx: AppContainer = Depends(get_ctx)):
    with ctx.db.session() as session:
        clip = session.get(Clip, clip_id)
        if not clip or not clip.thumbnail_path:
            raise HTTPException(status_code=404, detail="Thumbnail not found")
        path = Path(clip.thumbnail_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file missing on disk")
    return FileResponse(path=str(path), media_type="image/jpeg")
