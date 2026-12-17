"""Health status, job management, and Flywheel Console API routes."""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
import uuid
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from autocruise.ai.privacy import is_remote
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.evidence.store import (
    compute_flakiness_stats,
    discover_run_entries,
    load_review_state,
    load_trace_steps,
)
from autocruise.learning.export import export_weigh_jsonl
from autocruise.learning.training import training_command
from autocruise.studio.state import ActiveJob, StudioContext, safe_resolve_http

logger = logging.getLogger(__name__)


class ExportDistillRequest(BaseModel):
    run_paths: list[str] = Field(default_factory=list)
    out_name: str = "distill_train.jsonl"
    source_filter: Literal["all", "s1", "s2"] = "all"
    only_succeeded: bool = True


class TrainRequest(BaseModel):
    base_model_dir: str | None = None
    train_jsonl: str
    calib_jsonl: str | None = None
    out_name: str = "weigh-2b-ui-next"
    epochs: int = 2
    lr: float = 2e-5


def build_flywheel_router(ctx: StudioContext) -> APIRouter:
    router = APIRouter()
    settings = ctx.settings

    @router.get("/api/status")
    def get_status() -> dict[str, Any]:
        rein_ok = False
        devices: list[dict[str, Any]] = []
        try:
            with ReinClient(base_url=settings.rein_url, token=settings.rein_token, timeout=2.0, autostart=False) as rc:
                devices = [d.model_dump() for d in rc.list_devices()]
                rein_ok = True
        except (ReinError, httpx.HTTPError, OSError, TypeError, ValueError, KeyError):
            rein_ok = False

        weigh_ok = False
        weigh_models: list[str] = []
        try:
            if is_remote(settings.weigh_url):
                raise ValueError("Studio health polling is local only.")
            r = httpx.get(f"{settings.weigh_url.rstrip('/')}/v1/models", timeout=2.0, trust_env=False)
            if r.is_success:
                weigh_ok = True
                data = r.json()
                weigh_models = [str(m.get("id", "")) for m in (data.get("data") or []) if m.get("id")]
        except (httpx.HTTPError, OSError, TypeError, ValueError, AttributeError):
            weigh_ok = False
            weigh_models = []

        cur = ctx.jobs.active()
        return {
            "rein": {"ok": rein_ok, "url": settings.rein_url, "devices": devices},
            "weigh": {
                "ok": weigh_ok,
                "url": settings.weigh_url,
                "models": weigh_models,
                "configured_model": settings.weigh_model,
            },
            "deny_words": settings.deny_words,
            "active_job": (
                {
                    "job_id": cur.job_id,
                    "kind": cur.kind,
                    "label": cur.label,
                    "status": cur.status,
                    "logs": cur.logs[-25:],
                }
                if cur is not None
                else None
            ),
        }

    @router.post("/api/abort")
    def abort_active_job() -> dict[str, Any]:
        cur = ctx.jobs.active()
        if cur is None:
            return {"aborted": False, "message": "No running job"}
        cur.abort_event.set()
        cur.logs.append("Abort requested by user.")
        return {"aborted": True, "job_id": cur.job_id}

    @router.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = ctx.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return {
            "job_id": job.job_id,
            "kind": job.kind,
            "label": job.label,
            "scenario_file": job.scenario_file,
            "status": job.status,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "logs": job.logs[-80:],
            "step_states": job.step_states,
            "result": job.result,
        }

    @router.get("/api/flywheel")
    def get_flywheel_summary() -> dict[str, Any]:
        runs = discover_run_entries(settings.runs_dir)
        state = load_review_state(settings.runs_dir)
        approved_count = sum(1 for v in state.values() if v == "approved")

        label_counts: dict[str, int] = {"done": 0, "tap": 0, "scroll": 0, "back": 0, "escalate": 0}
        for r in runs[:40]:
            if not r["succeeded"]:
                continue
            tf = safe_resolve_http(settings.runs_dir, r["rel_path"]) / "trace.jsonl"
            try:
                for st in load_trace_steps(tf):
                    k = st.decision.action.kind
                    if k == "done":
                        label_counts["done"] += 1
                    elif k == "tap":
                        label_counts["tap"] += 1
                    elif k in ("scroll_down", "scroll_up"):
                        label_counts["scroll"] += 1
                    elif k == "back":
                        label_counts["back"] += 1
                    else:
                        label_counts["escalate"] += 1
            except (OSError, ValueError, TypeError, AttributeError):
                logger.debug("Skipping unreadable record", exc_info=True)
                continue

        weigh_models_local: list[dict[str, Any]] = []
        search_roots: list[tuple[str, Any]] = []
        if settings.models_dir and settings.models_dir.is_dir():
            search_roots.append(("project", settings.models_dir))
        if settings.weigh_dir and (settings.weigh_dir / "models").is_dir():
            search_roots.append(("shared", settings.weigh_dir / "models"))

        if settings.weigh_dir and settings.user_models_dir.is_dir():
            search_roots.append(("user", settings.user_models_dir))

        seen_dirs: set[str] = set()
        for scope, root_models in search_roots:
            for cfg_path in sorted(root_models.glob("*/weigh.json")):
                resolved_dir = str(cfg_path.parent.resolve())
                if resolved_dir in seen_dirs:
                    continue
                seen_dirs.add(resolved_dir)
                try:
                    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                    weigh_models_local.append(
                        {
                            "name": raw.get("name", cfg_path.parent.name),
                            "dir": resolved_dir if scope != "shared" else f"models/{cfg_path.parent.name}",
                            "scope": scope,
                            "base_model": raw.get("base_model", ""),
                            "has_adapter": bool(raw.get("adapter")),
                            "calibration": raw.get("calibration", {}),
                        }
                    )
                except (OSError, ValueError, TypeError, AttributeError):
                    logger.debug("Skipping unreadable record", exc_info=True)
                    continue

        return {
            "runs_total": len(runs),
            "approved_heals": approved_count,
            "label_counts": label_counts,
            "recent_runs": runs[:20],
            "flakiness": compute_flakiness_stats(settings.runs_dir)[:20],
            "local_weigh_models": weigh_models_local,
            "weigh_model": settings.weigh_model,
            "weigh_dir_configured": settings.weigh_dir is not None,
        }

    @router.post("/api/flywheel/export")
    def flywheel_export(req: ExportDistillRequest) -> dict[str, Any]:
        targets = (
            [safe_resolve_http(settings.runs_dir, p) for p in req.run_paths]
            if req.run_paths
            else [settings.runs_dir]
        )
        out_path = safe_resolve_http(settings.runs_dir / "distill", req.out_name)
        count = export_weigh_jsonl(
            targets,
            out_path,
            source_filter=req.source_filter,
            only_succeeded=req.only_succeeded,
        )
        return {"exported": count, "out_path": str(out_path)}

    @router.post("/api/flywheel/train")
    def flywheel_train(req: TrainRequest) -> dict[str, Any]:
        if settings.weigh_dir is None or not settings.weigh_dir.is_dir():
            raise HTTPException(
                status_code=400,
                detail="weigh_dir is not configured. Launch with `autocruise studio --weigh-dir /path/to/weigh`.",
            )
        if ctx.jobs.active() is not None:
            raise HTTPException(status_code=409, detail="Another job is already running")

        job = ActiveJob(
            job_id=f"train-{uuid.uuid4().hex[:8]}",
            kind="train",
            label=req.out_name,
        )
        ctx.jobs.register(job)

        out_target = (
            str((settings.models_dir / req.out_name).resolve())
            if settings.models_dir is not None
            else f"models/{req.out_name}"
        )
        cmd = training_command(
            weigh_dir=settings.weigh_dir,
            default_model=settings.weigh_model,
            out_target=out_target,
            base_model_dir=req.base_model_dir,
            train_jsonl=req.train_jsonl,
            epochs=req.epochs,
            lr=req.lr,
            calib_jsonl=req.calib_jsonl,
        )

        def _worker() -> None:
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    job.logs.append(line.rstrip())
                    if job.abort_event.is_set():
                        proc.terminate()
                        job.status = "aborted"
                        return
                rc = proc.wait()
                job.status = "done" if rc == 0 else "failed"
            except Exception as exc:  # noqa: BLE001 - report worker failures to the job owner
                job.logs.append(f"ERROR: {exc}")
                job.status = "failed"
            finally:
                job.finished_at = time.time()

        threading.Thread(target=_worker, daemon=True).start()
        return {"job_id": job.job_id, "status": "running", "cmd": " ".join(cmd)}

    return router
