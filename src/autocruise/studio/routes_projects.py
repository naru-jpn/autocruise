"""Multi-project registry & workspace switching routes for Studio."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from autocruise.project.workspace import load_project_registry, register_project
from autocruise.studio.state import StudioContext


class SelectProjectRequest(BaseModel):
    path: str


class RegisterProjectRequest(BaseModel):
    path: str
    name: str | None = None
    select: bool = True


def build_projects_router(ctx: StudioContext) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        entries = load_project_registry(ctx.settings.registry_path)
        current_path = str(ctx.settings.workspace_dir.resolve())
        current_name = ctx.settings.project_name or ctx.settings.workspace_dir.name
        if not any(str(Path(e.path).resolve()) == current_path for e in entries):
            entries = [{"name": current_name, "path": current_path}] + [e.model_dump() for e in entries]
        else:
            entries = [e.model_dump() for e in entries]
        return {
            "current": {"name": current_name, "path": current_path},
            "projects": entries,
        }

    @router.post("/api/projects/select")
    def select_project(req: SelectProjectRequest) -> dict[str, Any]:
        if ctx.jobs.active() is not None:
            raise HTTPException(
                status_code=409,
                detail="Cannot switch project while a background job is running",
            )
        target = Path(req.path).expanduser().resolve()
        if not target.is_dir():
            raise HTTPException(status_code=404, detail=f"Project directory not found: {target}")
        ctx.switch_project(target)
        register_project(
            target,
            name=ctx.settings.project_name,
            registry_path=ctx.settings.registry_path,
        )
        return {
            "current": {
                "name": ctx.settings.project_name,
                "path": str(ctx.settings.workspace_dir),
            }
        }

    @router.post("/api/projects/register")
    def add_project(req: RegisterProjectRequest) -> dict[str, Any]:
        target = Path(req.path).expanduser().resolve()
        if not target.is_dir():
            raise HTTPException(status_code=404, detail=f"Directory not found: {target}")
        entry = register_project(
            target,
            name=req.name,
            registry_path=ctx.settings.registry_path,
        )
        if req.select and ctx.jobs.active() is None:
            ctx.switch_project(target)
        return {"registered": entry.model_dump()}

    return router
