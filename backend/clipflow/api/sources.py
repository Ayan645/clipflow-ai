from __future__ import annotations

import httpx
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import (
    DetectMomentsRequest,
    LocalSourceIngestRequest,
    SourcePermissionUpdateRequest,
    TranscribeRequest,
    UrlSourceIngestRequest,
)
from clipflow.container import AppContainer
from clipflow.db.models import SourceMedia
from clipflow.services.creative import CreativePlanRequest, CreativeRenderRequest, build_creative_plan, render_creative
from clipflow.services.ingestion import ALLOWED_VIDEO_EXTENSIONS, staged_file, verify_source_file
from clipflow.services.trailer import TrailerRequest, plan_trailer, render_trailer

router = APIRouter(prefix="/api/sources", tags=["sources"])


@router.get("")
def list_sources(ctx: AppContainer = Depends(get_ctx)):
    return ctx.ingestion.list_sources()


@router.get("/{source_id}")
def get_source(source_id: int, ctx: AppContainer = Depends(get_ctx)):
    item = ctx.ingestion.get_source(source_id)
    if not item:
        raise HTTPException(status_code=404, detail="Source not found")
    return item


@router.get("/{source_id}/video")
def stream_source_video(source_id: int, ctx: AppContainer = Depends(get_ctx)):
    with ctx.db.session() as session:
        src = session.get(SourceMedia, source_id)
        if not src:
            raise HTTPException(status_code=404, detail="Source not found")
        try:
            path = verify_source_file(src)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path=str(path), media_type="video/mp4")


@router.get("/{source_id}/transcript")
def get_transcript(source_id: int, ctx: AppContainer = Depends(get_ctx)):
    try:
        return ctx.ingestion.get_transcript(source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


def _run_creative(source_id: int, ctx: AppContainer, request, operation):
    with ctx.db.session() as session:
        source = session.get(SourceMedia, source_id)
        if source is None:
            raise HTTPException(status_code=404, detail="Source not found")
        session.expunge(source)
    try:
        return operation(ctx.settings, source, request)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/{source_id}/creative-plan")
def plan_creative_source(source_id: int, request: CreativePlanRequest, ctx: AppContainer = Depends(get_ctx)):
    return _run_creative(source_id, ctx, request, build_creative_plan)


@router.post("/{source_id}/creative-render")
def render_creative_source(source_id: int, request: CreativeRenderRequest, ctx: AppContainer = Depends(get_ctx)):
    path = _run_creative(source_id, ctx, request, render_creative)
    return FileResponse(path, media_type="video/mp4", filename=path.name)


def _run_trailer(source_id: int, ctx: AppContainer, request: TrailerRequest, operation):
    with ctx.db.session() as session:
        music = session.get(SourceMedia, request.music_source_id)
        if music is None:
            raise HTTPException(status_code=404, detail="Music source not found")
        session.expunge(music)
    return _run_creative(source_id, ctx, request, lambda settings, film, cue: operation(settings, film, music, cue))


@router.post("/{source_id}/trailer-plan")
def plan_source_trailer(source_id: int, request: TrailerRequest, ctx: AppContainer = Depends(get_ctx)):
    return _run_trailer(source_id, ctx, request, plan_trailer)


@router.post("/{source_id}/trailer-render")
def render_source_trailer(source_id: int, request: TrailerRequest, ctx: AppContainer = Depends(get_ctx)):
    path = _run_trailer(source_id, ctx, request, render_trailer)
    return FileResponse(path, media_type="video/mp4", filename=path.name)


@router.post("/ingest-local", status_code=201)
def ingest_local(req: LocalSourceIngestRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        res = ctx.ingestion.ingest_local_file(
            req.file_path,
            title=req.title,
            ownership_type=req.ownership_type,
            rights_holder=req.rights_holder,
            license_reference=req.license_reference,
            permission_verified=req.permission_verified,
            allowed_campaign_ids=req.allowed_campaign_ids,
            permission_notes=req.permission_notes,
            copy_to_managed=req.copy_to_managed,
            language_hint=req.language_hint,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    source_id = res["source"]["id"]
    if req.auto_transcribe and res["source"]["transcription_status"] == "pending":
        job = ctx.queue.enqueue(
            "ingest_transcribe",
            target_type="source",
            target_id=source_id,
            payload={"source_id": source_id, "force": False, "language_hint": req.language_hint},
        )
        res["transcription_job_id"] = job.id
    return res


@router.post("/ingest-url", status_code=201)
def ingest_url(req: UrlSourceIngestRequest, ctx: AppContainer = Depends(get_ctx)):
    try:
        res = ctx.ingestion.ingest_campaign_download(
            req.url,
            title=req.title,
            ownership_type=req.ownership_type,
            rights_holder=req.rights_holder,
            license_reference=req.license_reference,
            permission_verified=req.permission_verified,
            allowed_campaign_ids=req.allowed_campaign_ids,
            permission_notes=req.permission_notes,
            language_hint=req.language_hint,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Download failed. Check the asset URL and network connection.") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    source_id = res["source"]["id"]
    if req.auto_transcribe and res["source"]["transcription_status"] == "pending":
        job = ctx.queue.enqueue(
            "ingest_transcribe",
            target_type="source",
            target_id=source_id,
            payload={"source_id": source_id, "force": False, "language_hint": req.language_hint},
        )
        res["transcription_job_id"] = job.id
    return res


@router.post("/upload", status_code=201)
def upload_source(
    file: UploadFile = File(...),
    title: str = Form(""),
    ownership_type: str = Form("owned_creator"),
    rights_holder: str = Form(""),
    license_reference: str = Form(""),
    permission_verified: bool = Form(False),
    permission_notes: str = Form(""),
    auto_transcribe: bool = Form(True),
    language_hint: str | None = Form(None),
    ctx: AppContainer = Depends(get_ctx),
):
    filename = file.filename or "upload.mp4"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension '{ext}'.")

    ctx.settings.sources_dir.mkdir(parents=True, exist_ok=True)
    try:
        with staged_file(ctx.settings.sources_dir, ext) as tmp_path:
            with open(tmp_path, "wb") as out_fh:
                shutil.copyfileobj(file.file, out_fh, length=1024 * 1024)
            res = ctx.ingestion.ingest_local_file(
                tmp_path,
                title=title or Path(filename).stem,
                ownership_type=ownership_type,
                rights_holder=rights_holder,
                license_reference=license_reference,
                permission_verified=permission_verified,
                permission_notes=permission_notes,
                copy_to_managed=True,
                language_hint=language_hint,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    source_id = res["source"]["id"]
    if auto_transcribe and res["source"]["transcription_status"] == "pending":
        job = ctx.queue.enqueue(
            "ingest_transcribe",
            target_type="source",
            target_id=source_id,
            payload={"source_id": source_id, "force": False, "language_hint": language_hint},
        )
        res["transcription_job_id"] = job.id
    return res


@router.patch("/{source_id}/permissions")
def update_permissions(
    source_id: int,
    req: SourcePermissionUpdateRequest,
    ctx: AppContainer = Depends(get_ctx),
):
    try:
        return ctx.ingestion.update_permissions(source_id, req.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/{source_id}/transcribe")
def trigger_transcribe(source_id: int, req: TranscribeRequest, ctx: AppContainer = Depends(get_ctx)):
    if not ctx.ingestion.get_source(source_id):
        raise HTTPException(status_code=404, detail="Source not found")
    if req.async_job:
        job = ctx.queue.enqueue(
            "ingest_transcribe",
            target_type="source",
            target_id=source_id,
            payload={"source_id": source_id, "force": req.force, "language_hint": req.language_hint},
            deduplicate=not req.force,
        )
        return {"queued": True, "job_id": job.id}
    try:
        with ctx.processing_slots:
            return ctx.transcription.transcribe_source(source_id, force=req.force, language_hint=req.language_hint)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{source_id}/detect-moments")
def trigger_detect_moments(source_id: int, req: DetectMomentsRequest, ctx: AppContainer = Depends(get_ctx)):
    if not ctx.ingestion.get_source(source_id):
        raise HTTPException(status_code=404, detail="Source not found")
    if req.async_job:
        job = ctx.queue.enqueue(
            "detect_moments",
            target_type="source",
            target_id=source_id,
            payload={
                "source_id": source_id,
                "campaign_id": req.campaign_id,
                "min_duration_sec": req.min_duration_sec,
                "max_duration_sec": req.max_duration_sec,
                "max_candidates": req.max_candidates,
                "use_gemini": req.use_gemini,
            },
            deduplicate=False,
        )
        return {"queued": True, "job_id": job.id}
    try:
        with ctx.processing_slots:
            return ctx.moments.detect_moments(
                source_id,
                campaign_id=req.campaign_id,
                min_duration_sec=req.min_duration_sec,
                max_duration_sec=req.max_duration_sec,
                max_candidates=req.max_candidates,
                use_gemini=req.use_gemini,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/{source_id}", status_code=204)
def delete_source(source_id: int, delete_file: bool = False, ctx: AppContainer = Depends(get_ctx)):
    try:
        ctx.ingestion.delete_source(source_id, delete_managed_file=delete_file)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
