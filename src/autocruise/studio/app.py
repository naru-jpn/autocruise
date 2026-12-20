"""FastAPI application factory for `autocruise studio` and its packaged Workbench."""

from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from autocruise.studio.routes_flywheel import build_flywheel_router
from autocruise.studio.routes_projects import build_projects_router
from autocruise.studio.routes_runs import build_runs_router
from autocruise.studio.routes_scenarios import build_scenarios_router
from autocruise.studio.state import (
    StudioContext,
    StudioSettings,
)

from .api import create_api
from .errors import LocalRequests

STATIC_DIR = Path(__file__).resolve().parent / "static"
WORKBENCH_DIR = Path(__file__).resolve().parent / "workbench"


class Assets(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        # Vite includes a content hash in every asset URL.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(settings: StudioSettings) -> FastAPI:
    ctx = StudioContext(settings=settings)
    api = create_api(replace(settings), ctx.capture)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            active = ctx.jobs.active()
            if active and active.worker:
                active.abort_event.set()
            try:
                api.state.sessions.close()
            finally:
                if active and active.worker:
                    active.worker.join()

    app = FastAPI(title="autocruise Studio", version=version("autocruise"), lifespan=lifespan)
    settings.scenarios_dir.mkdir(parents=True, exist_ok=True)
    settings.runs_dir.mkdir(parents=True, exist_ok=True)

    app.state.capture = ctx.capture
    app.add_middleware(LocalRequests)
    # Legacy project switches must not change the project bound to v1.
    app.mount("/api/v1", api)
    if not settings.demo:
        app.include_router(build_projects_router(ctx))
        app.include_router(build_flywheel_router(ctx))
        app.include_router(build_scenarios_router(ctx))
        app.include_router(build_runs_router(ctx))

    assets = WORKBENCH_DIR / "assets"
    if assets.is_dir():
        app.mount("/assets", Assets(directory=assets), name="workbench-assets")

    @app.get("/", response_class=HTMLResponse)
    def workbench() -> HTMLResponse:
        index = WORKBENCH_DIR / "index.html"
        if not index.is_file() or not assets.is_dir():
            return HTMLResponse(
                "<h1>Studio assets missing</h1><p>Reinstall autocruise or run "
                "<code>npm --prefix studio run bundle</code> in a source checkout.</p>",
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        return HTMLResponse(index.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/legacy", response_class=HTMLResponse)
    def legacy() -> HTMLResponse:
        idx_file = STATIC_DIR / "index.html"
        if not idx_file.is_file():
            return HTMLResponse("<h1>autocruise Studio static assets missing</h1>", status_code=500)
        return HTMLResponse(idx_file.read_text(encoding="utf-8"))

    return app
