"""Run Inspector and Heal & Review Queue API routes."""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from autocruise.evidence.store import (
    discover_run_entries,
    load_review_state,
    load_trace_steps,
    save_review_state,
)
from autocruise.scenarios.repair import repair_locator
from autocruise.studio.state import StudioContext, safe_resolve_http

logger = logging.getLogger(__name__)


class HealActionRequest(BaseModel):
    key: str  # "<run_rel_path>#<step>"
    decision: Literal["approved", "ignored", "patched", "pending"]
    scenario_name: str | None = None
    step_index: int | None = None


def build_runs_router(ctx: StudioContext) -> APIRouter:
    router = APIRouter()
    settings = ctx.settings

    @router.get("/api/runs")
    def list_runs() -> list[dict[str, Any]]:
        return discover_run_entries(settings.runs_dir)

    @router.get("/api/runs/{run_rel:path}/steps")
    def get_run_steps(run_rel: str) -> dict[str, Any]:
        run_dir = safe_resolve_http(settings.runs_dir, run_rel)
        tf = run_dir / "trace.jsonl"
        if not tf.is_file():
            raise HTTPException(status_code=404, detail="trace.jsonl not found")
        steps = load_trace_steps(tf)
        return {
            "rel_path": run_rel,
            "steps": [s.model_dump(mode="json") for s in steps],
        }

    @router.get("/api/runs/{run_rel:path}/frames/{frame_name}")
    def get_run_frame(run_rel: str, frame_name: str) -> Response:
        run_dir = safe_resolve_http(settings.runs_dir, run_rel)
        frame_path = safe_resolve_http(run_dir / "frames", frame_name)
        if not frame_path.is_file():
            raise HTTPException(status_code=404, detail="Frame not found")
        return FileResponse(frame_path, media_type="image/jpeg")

    @router.get("/api/runs/{run_rel:path}/audio/{clip_name}")
    def get_run_audio(run_rel: str, clip_name: str) -> Response:
        run_dir = safe_resolve_http(settings.runs_dir, run_rel)
        clip_path = safe_resolve_http(run_dir / "audio", clip_name)
        if not clip_path.is_file():
            raise HTTPException(status_code=404, detail="Audio clip not found")
        media_type = "audio/mp4" if clip_path.suffix.lower() == ".m4a" else "audio/wav"
        return FileResponse(clip_path, media_type=media_type)

    @router.get("/api/heals")
    def list_heals() -> list[dict[str, Any]]:
        state = load_review_state(settings.runs_dir)
        items: list[dict[str, Any]] = []
        for entry in discover_run_entries(settings.runs_dir):
            run_dir = safe_resolve_http(settings.runs_dir, entry["rel_path"])
            tf = run_dir / "trace.jsonl"
            if not tf.is_file():
                continue
            try:
                steps = load_trace_steps(tf)
            except (OSError, ValueError, TypeError, AttributeError):
                logger.debug("Skipping unreadable record", exc_info=True)
                continue
            for st in steps:
                reason = st.decision.escalation_reason or ""
                if not st.action_error and (reason.startswith("replay_heal") or reason == "replay_recovery"):
                    key = f"{entry['rel_path']}#{st.step}"
                    items.append(
                        {
                            "key": key,
                            "run_rel": entry["rel_path"],
                            "run_id": st.run_id,
                            "step": st.step,
                            "goal": st.goal,
                            "current_app": st.current_app,
                            "source": st.decision.source,
                            "action": st.decision.action.model_dump(),
                            "escalation_reason": reason,
                            "frame_url": f"/api/runs/{entry['rel_path']}/{st.image}",
                            "review_status": state.get(key, "pending"),
                            "timestamp": st.timestamp,
                        }
                    )
        return items

    @router.post("/api/heals/action")
    def update_heal_review(req: HealActionRequest) -> dict[str, Any]:
        patched_scenario = None
        if req.decision == "patched":
            if not req.scenario_name or req.step_index is None or "#" not in req.key:
                raise HTTPException(400, "Select a scenario, step and recorded action.")
            run_rel, step_str = req.key.rsplit("#", 1)
            run_dir = safe_resolve_http(settings.runs_dir, run_rel)
            sc_path = safe_resolve_http(settings.scenarios_dir, req.scenario_name)
            try:
                steps = load_trace_steps(run_dir / "trace.jsonl")
                trace = next((step for step in steps if step.step == int(step_str)), None)
                if trace is None:
                    raise ValueError("Recorded step not found.")
                repair_locator(sc_path, req.step_index, trace)
            except (ValueError, FileNotFoundError) as exc:
                raise HTTPException(400, str(exc)) from exc
            patched_scenario = sc_path.name
        state = load_review_state(settings.runs_dir)
        state[req.key] = req.decision
        save_review_state(settings.runs_dir, state)
        return {"key": req.key, "review_status": req.decision, "patched": patched_scenario}

    return router
