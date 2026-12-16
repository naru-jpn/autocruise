"""Scenario CRUD, lint, missing-ID report, replay, and live device routes."""

from __future__ import annotations

import base64
import threading
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from autocruise.core.models import Action, Element
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.evidence.store import discover_run_entries, list_scenario_files
from autocruise.execution.events import RunEvent
from autocruise.execution.interruptions import preflight
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.runner import Connection, Runner, RunRequest
from autocruise.reporting.analysis import (
    build_missing_id_report_from_scenario,
    render_missing_id_html,
    render_missing_id_markdown,
)
from autocruise.scenarios import documents
from autocruise.scenarios.compiler import compile_traces_to_scenario, unique_locator
from autocruise.scenarios.lint import lint_scenario
from autocruise.scenarios.loader import load_scenario, save_scenario, scenario_data
from autocruise.scenarios.models import Scenario, ScenarioStep
from autocruise.studio.state import ActiveJob, StudioContext, safe_resolve_http


class SourceRequest(BaseModel):
    raw: str


class CompileRequest(BaseModel):
    run_paths: list[str]
    name: str
    app: str | None = None


class ReplayRequest(BaseModel):
    serial: str | None = None
    app: str | None = None
    fallback: Literal["none", "s1", "hybrid"] | None = None
    ai_assert: Literal["off", "on", "diff"] | None = None
    profile: str | None = None
    weigh_model: str | None = None
    s2_provider: Literal["openai", "gemini", "anthropic", "openai-compatible"] | None = None
    s2_model: str | None = None
    vars: dict[str, str] = Field(default_factory=dict)
    max_recovery_steps: int | None = None


class LiveActRequest(BaseModel):
    serial: str | None = None
    app: str | None = None
    action: Action
    elements: list[dict[str, Any]] = Field(default_factory=list)
    force: bool = False
    record_to_scenario: str | None = None
    intent: str = ""


def build_scenarios_router(ctx: StudioContext) -> APIRouter:
    router = APIRouter()
    settings = ctx.settings

    @router.get("/api/scenarios")
    def list_scenarios() -> list[dict[str, Any]]:
        runs = discover_run_entries(settings.runs_dir)
        items: list[dict[str, Any]] = []
        for path in list_scenario_files(settings.scenarios_dir):
            try:
                sc = load_scenario(path)
            except (OSError, ValueError) as exc:
                items.append({"file": path.name, "name": path.stem, "error": str(exc)})
                continue
            latest_run = next((r for r in runs if r["goal"] == sc.name), None)
            lint = lint_scenario(sc)
            items.append(
                {
                    "file": path.name,
                    "name": sc.name,
                    "app": sc.app,
                    "platform": sc.platform,
                    "strict_locators": sc.strict_locators,
                    "step_count": len(sc.steps),
                    "lint": {
                        "strong": lint.strong,
                        "medium": lint.medium,
                        "weak": lint.weak,
                    },
                    "vars": sc.vars,
                    "latest_run": latest_run,
                }
            )
        return items

    @router.get("/api/scenarios/{filename}")
    def get_scenario(filename: str) -> dict[str, Any]:
        path = safe_resolve_http(settings.scenarios_dir, filename)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Scenario not found")
        sc = load_scenario(path, expand=False)
        return {
            "file": path.name,
            "scenario": sc.model_dump(mode="json", by_alias=True, exclude_none=True, exclude_defaults=True),
            "lint": lint_scenario(sc).model_dump(mode="json"),
            "raw": path.read_text(encoding="utf-8"),
        }

    @router.put("/api/scenarios/{filename}/source")
    def update_source(filename: str, request: SourceRequest):
        path = safe_resolve_http(settings.scenarios_dir, filename)
        if path.suffix.lower() not in (".yaml", ".yml", ".json"):
            raise HTTPException(400, "Invalid file type")
        try:
            data = documents.parse(request.raw, path)
            load_scenario(path, data=data, root=settings.workspace_dir)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(request.raw, encoding="utf-8")
        return {"saved": filename}

    @router.put("/api/scenarios/{filename}")
    def update_scenario(filename: str, scenario: Scenario) -> dict[str, Any]:
        path = safe_resolve_http(settings.scenarios_dir, filename)
        try:
            load_scenario(path, data=scenario_data(scenario), root=settings.workspace_dir)
            save_scenario(scenario, path)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {
            "saved": path.name,
            "raw": path.read_text(encoding="utf-8"),
            "scenario": load_scenario(path, expand=False).model_dump(
                mode="json", by_alias=True, exclude_none=True, exclude_defaults=True
            ),
            "step_count": len(scenario.steps),
            "lint": lint_scenario(scenario).model_dump(mode="json"),
        }

    @router.get("/api/scenarios/{filename}/missing-ids")
    def get_scenario_missing_ids(filename: str, weak_only: bool = False) -> dict[str, Any]:
        path = safe_resolve_http(settings.scenarios_dir, filename)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Scenario not found")
        sc = load_scenario(path)
        report = build_missing_id_report_from_scenario(
            sc,
            runs_dir=settings.runs_dir,
            weak_only=weak_only,
        )
        return report.model_dump(mode="json")

    @router.get("/api/scenarios/{filename}/missing-ids/export")
    def export_scenario_missing_ids(
        filename: str,
        format: Literal["html", "md", "json"] = "html",
        weak_only: bool = False,
    ) -> Response:
        path = safe_resolve_http(settings.scenarios_dir, filename)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Scenario not found")
        sc = load_scenario(path)
        report = build_missing_id_report_from_scenario(
            sc,
            runs_dir=settings.runs_dir,
            weak_only=weak_only,
        )
        if format == "md":
            return Response(
                content=render_missing_id_markdown(report),
                media_type="text/markdown; charset=utf-8",
            )
        if format == "json":
            return Response(
                content=report.model_dump_json(indent=2) + "\n",
                media_type="application/json; charset=utf-8",
            )
        return HTMLResponse(render_missing_id_html(report))

    @router.post("/api/scenarios/compile")
    def compile_scenario(req: CompileRequest) -> dict[str, Any]:
        trace_files = []
        for rel in req.run_paths:
            run_dir = safe_resolve_http(settings.runs_dir, rel)
            tf = run_dir / "trace.jsonl" if run_dir.is_dir() else run_dir
            if tf.is_file():
                trace_files.append(tf)
        if not trace_files:
            raise HTTPException(status_code=400, detail="No valid trace files selected")
        sc = compile_traces_to_scenario(trace_files, name=req.name, app=req.app)
        safe_stem = "".join(c if (c.isalnum() or c in "-_") else "_" for c in req.name) or "scenario"
        out_path = safe_resolve_http(settings.scenarios_dir, f"{safe_stem}.yaml")
        save_scenario(sc, out_path)
        return {"file": out_path.name, "steps": len(sc.steps)}

    @router.post("/api/scenarios/{filename}/replay")
    def start_scenario_replay(filename: str, req: ReplayRequest) -> dict[str, Any]:
        if ctx.jobs.active() is not None:
            raise HTTPException(status_code=409, detail="Another job is already running")
        path = safe_resolve_http(settings.scenarios_dir, filename)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Scenario not found")
        try:
            sc = load_scenario(path, root=settings.workspace_dir, profile=req.profile, variables=req.vars)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        job = ActiveJob(
            job_id=f"replay-{uuid.uuid4().hex[:8]}",
            kind="replay",
            label=sc.name,
            scenario_file=path.name,
        )
        ctx.jobs.register(job)

        def observe(event: RunEvent) -> None:
            if job.abort_event.is_set():
                raise InterruptedError("Aborted by user")
            if event.kind == "run_started":
                job.step_states.clear()
            if event.index is None:
                return
            position = sc.steps[event.index].parent_position
            state = job.step_states.setdefault(
                position if position is not None else event.index,
                {"status": "running", "source": "", "latency_ms": 0},
            )
            if event.trace is not None:
                st = event.trace
                d = st.decision
                extra = f" [{d.escalation_reason}]" if d.escalation_reason else ""
                job.logs.append(
                    f"[step {st.step:02d}] {d.source.upper()} -> {d.action.format_short()}{extra} ({d.latency_ms:.0f}ms)"
                )
                state.update(source=d.source, latency_ms=round(d.latency_ms))
            elif event.kind in ("step_passed", "step_recovered", "step_failed"):
                if event.kind == "step_passed" and state["status"] == "recovered":
                    return
                state["status"] = {
                    "step_passed": "passed",
                    "step_recovered": "recovered",
                    "step_failed": "failed",
                }[event.kind]

        def _worker() -> None:
            try:
                connection = Connection(
                    serial=req.serial,
                    app=req.app,
                    rein_url=None if req.profile else settings.rein_url,
                    rein_token=settings.rein_token,
                    weigh_url=None
                    if req.profile or settings.weigh_url == "http://127.0.0.1:8000"
                    else settings.weigh_url,
                    weigh_model=req.weigh_model,
                    s2_provider=req.s2_provider,
                    s2_model=req.s2_model,
                )
                policy = ReplayConfig(
                    limits={"max_steps": req.max_recovery_steps} if req.max_recovery_steps is not None else {}
                )
                if req.fallback is not None:
                    policy.fallback = req.fallback
                if req.ai_assert is not None:
                    policy.ai_assert = req.ai_assert
                runner = Runner.from_project(
                    settings.workspace_dir, connection, profile=req.profile, policy=policy
                )
                run_id = f"ui-{path.stem}-{job.job_id}"
                request = RunRequest(
                    sc, sc.name, req.vars, settings.runs_dir, retries=runner.project.retries, run_id=run_id
                )
                sensitive = preflight(sc, runner.policy)

                def check():
                    if job.abort_event.is_set():
                        raise InterruptedError

                binding = ctx.capture.binding(runner, sc, sensitive=sensitive, check=check)
                with runner.replay_session(app=sc.app, binding=binding) as session:
                    result = runner.run(request, session, on_event=observe)
                job.result = result.model_dump(mode="json")
                job.logs.append(
                    f"{result.status} | attempts {result.attempts} | skipped checks {result.verification.skipped}"
                )
                for name, usage in result.ai.providers.items():
                    job.logs.append(
                        f"AI {name} ({usage.model}) {usage.calls} calls, {usage.duration_ms:.0f}ms"
                    )
                if result.recovery.suggested_locator:
                    job.logs.append(f"Review only, suggested locator {result.recovery.suggested_locator}")
                if not result.quality.passed:
                    job.logs.append("Quality gate rejected: " + ", ".join(result.quality.violations))
                for event in result.interruptions:
                    job.logs.append(f"Interruption: {event.name} ({event.duration_sec:.2f}s)")
                job.status = "done"
            except InterruptedError:
                job.status = "aborted"
            except Exception as exc:  # noqa: BLE001 - report worker failures to the job owner
                job.logs.append(f"ERROR: {exc}")
                job.status = "failed"
            finally:
                job.finished_at = time.time()

        job.worker = threading.Thread(target=_worker, daemon=True)
        job.worker.start()
        return {"job_id": job.job_id, "status": "running"}

    @router.get("/api/device/observe")
    def device_observe(
        serial: str | None = None,
        app: str | None = None,
        grid: bool = False,
    ) -> dict[str, Any]:
        try:
            with ReinClient(
                base_url=settings.rein_url,
                token=settings.rein_token,
                app=app,
                grid=100 if grid else False,
            ) as rc:
                dev = rc.resolve_device(serial)
                with ctx.leases.preview(dev.serial) as validate:
                    obs = rc.observe(dev, step=1)
                    validate()
        except ReinError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return {
            "device": dev.model_dump(),
            "current_app": obs.current_app,
            "media_type": obs.image_media_type,
            "screenshot_b64": base64.b64encode(obs.screenshot_bytes).decode("ascii"),
            "elements": [e.model_dump() for e in obs.elements],
        }

    @router.post("/api/device/act")
    def device_act(req: LiveActRequest) -> dict[str, Any]:
        if req.action.at is not None:
            # This legacy endpoint accepts client-supplied frames without a bound observation.
            raise HTTPException(status_code=400, detail="Use scenario replay for element-relative taps.")
        elements = [Element.model_validate(e) for e in req.elements]
        if (
            not req.force
            and req.action.kind == "tap"
            and req.action.target is not None
            and 0 <= req.action.target < len(elements)
        ):
            txt = elements[req.action.target].text
            for word in settings.deny_words:
                if word and word in txt:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Blocked by deny list ({word!r} in {txt!r}). Pass force=true to override.",
                    )
        try:
            with ReinClient(
                base_url=settings.rein_url,
                token=settings.rein_token,
                app=req.app,
            ) as rc:
                dev = rc.resolve_device(req.serial)
                with ctx.capture.exclusive(dev.serial):
                    rc.act(dev, req.action, elements)
                    obs = rc.observe(dev, step=1)
        except ReinError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        recorded_step_added = False
        if req.record_to_scenario:
            sc_path = safe_resolve_http(settings.scenarios_dir, req.record_to_scenario)
            if sc_path.is_file():
                sc = load_scenario(sc_path, expand=False)
            else:
                sc = Scenario(
                    name=sc_path.stem,
                    app=req.app or obs.current_app,
                    platform=dev.platform,
                    steps=[],
                )
            loc = None
            if (
                req.action.kind == "tap"
                and req.action.target is not None
                and 0 <= req.action.target < len(elements)
            ):
                el = elements[req.action.target]
                loc = unique_locator(el, elements)
            if req.action.kind in ("tap", "tap_xy", "scroll_down", "scroll_up", "back", "type"):
                sc.steps.append(
                    ScenarioStep(
                        action=req.action.kind,
                        intent=req.intent or sc.name,
                        locator=loc,
                        x=req.action.x,
                        y=req.action.y,
                        secret=f"INPUT_{len(sc.steps) + 1}" if req.action.kind == "type" else None,
                    )
                )
                save_scenario(sc, sc_path)
                recorded_step_added = True

        return {
            "ok": True,
            "recorded": recorded_step_added,
            "current_app": obs.current_app,
            "screenshot_b64": base64.b64encode(obs.screenshot_bytes).decode("ascii"),
            "elements": [e.model_dump() for e in obs.elements],
        }

    return router
