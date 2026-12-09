from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from clipflow.api.deps import get_ctx
from clipflow.api.schemas import RuntimeSettingsUpdateRequest, SecretSetRequest
from clipflow.container import AppContainer
from clipflow.core.hardware import detect_hardware
from clipflow.core.secrets import SUPPORTED_SECRET_KEYS

router = APIRouter(prefix="/api/system", tags=["system"])


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / (1024 * 1024), 2)


@router.get("/health")
def health():
    return {"status": "ok", "service": "clipflow-ai"}


@router.get("/status")
def system_status(ctx: AppContainer = Depends(get_ctx)):
    caps = detect_hardware(ctx.settings.hardware_profile)
    jobs = ctx.queue.list_jobs(limit=200)
    queue_counts = {
        "queued": sum(1 for j in jobs if j.status == "queued"),
        "running": sum(1 for j in jobs if j.status == "running"),
        "completed": sum(1 for j in jobs if j.status == "completed"),
        "dead_letter": sum(1 for j in jobs if j.status == "dead_letter"),
    }
    disk_mb = {
        "sources_mb": _dir_size_mb(ctx.settings.sources_dir),
        "audio_cache_mb": _dir_size_mb(ctx.settings.audio_cache_dir),
        "transcript_cache_mb": _dir_size_mb(ctx.settings.transcript_cache_dir),
        "scene_cache_mb": _dir_size_mb(ctx.settings.scene_cache_dir),
        "models_cache_mb": _dir_size_mb(ctx.settings.models_dir),
        "renders_mb": _dir_size_mb(ctx.settings.renders_dir),
        "exports_mb": _dir_size_mb(ctx.settings.exports_dir),
    }
    return {
        "settings": {
            "user_country": ctx.settings.user_country,
            "hardware_profile": ctx.settings.hardware_profile,
            "whisper_model": ctx.settings.whisper_model,
            "fallback_whisper_model": ctx.settings.fallback_whisper_model,
            "gemini_model": ctx.settings.gemini_model,
            "max_concurrent_jobs": ctx.queue.max_workers,
            "cache_max_gb": ctx.settings.cache_max_gb,
        },
        "hardware": caps.to_dict(),
        "queue": queue_counts,
        "disk_mb": disk_mb,
        "secrets": ctx.secrets.list_status(),
    }


@router.put("/settings")
def update_runtime_settings(req: RuntimeSettingsUpdateRequest, ctx: AppContainer = Depends(get_ctx)):
    if req.user_country is not None:
        ctx.settings.user_country = req.user_country.upper().strip()
    if req.hardware_profile is not None:
        ctx.settings.hardware_profile = req.hardware_profile
    if req.whisper_model is not None:
        ctx.settings.whisper_model = req.whisper_model.strip()
    if req.gemini_model is not None:
        ctx.settings.gemini_model = req.gemini_model.strip()
    return {
        "user_country": ctx.settings.user_country,
        "hardware_profile": ctx.settings.hardware_profile,
        "whisper_model": ctx.settings.whisper_model,
        "gemini_model": ctx.settings.gemini_model,
    }


@router.put("/secrets/{key}")
def set_secret(key: str, req: SecretSetRequest, ctx: AppContainer = Depends(get_ctx)):
    if key not in SUPPORTED_SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unsupported secret key '{key}'.")
    try:
        ctx.secrets.set_secret(key, req.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"key": key, "configured": True, "masked_preview": ctx.secrets.mask_secret(req.value)}


@router.delete("/secrets/{key}", status_code=204)
def delete_secret(key: str, ctx: AppContainer = Depends(get_ctx)):
    if key not in SUPPORTED_SECRET_KEYS:
        raise HTTPException(status_code=400, detail=f"Unsupported secret key '{key}'.")
    ctx.secrets.delete_secret(key)


@router.post("/cache/cleanup")
def cleanup_caches(
    clear_audio: bool = True,
    clear_scenes: bool = True,
    clear_exports: bool = False,
    ctx: AppContainer = Depends(get_ctx),
):
    freed_bytes = 0
    targets: list[Path] = []
    if clear_audio:
        targets.append(ctx.settings.audio_cache_dir)
    if clear_scenes:
        targets.append(ctx.settings.scene_cache_dir)
    if clear_exports:
        targets.append(ctx.settings.exports_dir)

    for folder in targets:
        if not folder.exists():
            continue
        for item in folder.rglob("*"):
            if item.is_file():
                freed_bytes += item.stat().st_size
                item.unlink(missing_ok=True)
    return {"freed_mb": round(freed_bytes / (1024 * 1024), 2)}


@router.get("/logs")
def get_logs(limit: int = 120, level: str | None = None, ctx: AppContainer = Depends(get_ctx)) -> dict[str, Any]:
    entries = ctx.log_ring.tail(limit=limit, level=level) if ctx.log_ring else []
    return {"entries": entries}
