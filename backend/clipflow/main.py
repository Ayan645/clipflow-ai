from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from clipflow.api import (
    analytics,
    autopilot,
    campaigns,
    clips,
    distribution,
    jobs,
    moments,
    sources,
    system,
    templates,
)
from clipflow.config import Settings
from clipflow.container import AppContainer


def create_app(
    settings: Settings | None = None,
    *,
    start_worker: bool = True,
    use_keyring: bool = True,
) -> FastAPI:
    ctx = AppContainer(settings=settings, use_keyring=use_keyring)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_worker:
            ctx.start()
        try:
            yield
        finally:
            if start_worker:
                ctx.shutdown()
            else:
                ctx.db.dispose()

    app = FastAPI(
        title="ClipFlow AI",
        version="0.1.0",
        description="Local-first workstation for paid short-form video clipping",
        lifespan=lifespan,
    )
    app.state.ctx = ctx

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8742",
            "http://127.0.0.1:8742",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def check_browser_origin(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and origin not in {
                str(request.base_url).rstrip("/"), "http://localhost:5173", "http://127.0.0.1:5173",
            }:
                return JSONResponse({"detail": "Use the local ClipFlow application."}, status_code=403)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    app.include_router(campaigns.router)
    app.include_router(autopilot.router)
    app.include_router(sources.router)
    app.include_router(moments.router)
    app.include_router(templates.router)
    app.include_router(clips.router)
    app.include_router(distribution.router)
    app.include_router(analytics.router)
    app.include_router(jobs.router)
    app.include_router(system.router)

    # Serve compiled React SPA in production mode when frontend/dist exists
    frontend_dist = (ctx.settings.base_dir / "frontend" / "dist").resolve()
    assets_dir = frontend_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        index_html = frontend_dist / "index.html"
        if index_html.exists():
            candidate = (frontend_dist / full_path).resolve()
            if full_path and frontend_dist in candidate.parents and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(index_html))
        return {
            "service": "ClipFlow AI API",
            "docs": "/docs",
            "message": "Frontend not built yet. Run npm run build in frontend/ or open Vite dev server.",
        }

    return app


app = create_app()
