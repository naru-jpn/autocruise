"""System 0 deterministic trace replay with constrained recovery."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

from autocruise.ai.protocols import System1, System2, VisualOracle
from autocruise.core.ids import generate_run_id
from autocruise.core.models import (
    Action,
    Category,
    DeviceInfo,
    Observation,
    RunResult,
    StepDecision,
    TraceStep,
)
from autocruise.devices.driver import DeviceDriver
from autocruise.devices.rein import ReinError
from autocruise.evidence.store import load_trace_steps
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.budget import Budget
from autocruise.execution.control import ExecutionControl
from autocruise.execution.events import EventSink
from autocruise.execution.failures import StopExecution, device_error, provider_error
from autocruise.execution.interruptions import intercept, poll, preflight, source_label
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.recovery import recover
from autocruise.execution.session import _ReplayCtx
from autocruise.scenarios.compiler import compile_trace_steps, replayable_steps
from autocruise.scenarios.models import Scenario, ScenarioStep
from autocruise.verification.baseline import (
    BaselineStore,
    compute_observation_fingerprint,
)

_HOME_SCREEN_APPS: frozenset[str] = frozenset(
    {
        "com.apple.springboard",
        "com.android.launcher",
        "com.android.launcher3",
        "com.google.android.apps.nexuslauncher",
    }
)

_LOCK_SCREEN_IDS: frozenset[str] = frozenset(
    {
        "call-to-action-label",
        "flashlight-orb-button",
        "system-orb-button-com.apple.camera.deeplink.button",
    }
)


def _is_lock_screen(obs: Observation) -> bool:
    """Detect iOS lock screen even when `current_app` still reports the foreground app."""
    ids = {el.id for el in obs.elements if el.id}
    hits = len(ids & _LOCK_SCREEN_IDS)
    return hits >= 2 or ("call-to-action-label" in ids and len(obs.elements) <= 10)


def _summarize_actual_texts(obs: Observation, limit: int = 12) -> list[str]:
    """Collect up to `limit` distinct non-empty visible texts/IDs for failure diagnostics."""
    seen: set[str] = set()
    out: list[str] = []
    for el in obs.elements:
        label = " ".join(el.text.split())[:40] if el.text else el.id
        if not label or label in seen:
            continue
        seen.add(label)
        out.append(label)
        if len(out) >= limit:
            break
    return out


class Replayer:
    """Replays recorded `trace.jsonl` trajectories via System 0 with optional AI recovery."""

    def __init__(self, config: ReplayConfig | None = None) -> None:
        self.config = config or ReplayConfig()

    def replay_steps(
        self,
        recorded_steps: list[TraceStep],
        device: DeviceInfo,
        rein: DeviceDriver,
        *,
        system1: System1 | None = None,
        system2: System2 | None = None,
        verifier: VisualOracle | None = None,
        trace_writer: TraceWriter | None = None,
        run_id: str | None = None,
        on_step: Callable[[TraceStep], None] | None = None,
        on_event: EventSink | None = None,
        control: ExecutionControl | None = None,
        budget: Budget | None = None,
    ) -> RunResult:
        """Replay raw `TraceStep` records by compiling them into an in-memory `Scenario`."""
        scenario = compile_trace_steps(
            replayable_steps(recorded_steps),
            name=recorded_steps[0].goal or "trace-replay",
        )
        return self.replay_scenario(
            scenario,
            device,
            rein,
            activate_app=False,
            budget=budget,
            system1=system1,
            system2=system2,
            verifier=verifier,
            trace_writer=trace_writer,
            run_id=run_id,
            on_step=on_step,
            on_event=on_event,
            control=control,
        )

    def _run_setup(
        self,
        resolved: Scenario,
        device: DeviceInfo,
        rein: DeviceDriver,
        *,
        activate_app: bool,
        ctx: _ReplayCtx,
    ) -> None:
        if resolved.setup is not None:
            if resolved.setup.relaunch and (not resolved.app or not hasattr(rein, "relaunch_app")):
                raise StopExecution(Category.CONFIGURATION, "relaunch_unavailable")
            if resolved.setup.open_url and not hasattr(rein, "open_url"):
                raise StopExecution(Category.CONFIGURATION, "open_url_unavailable")
            if resolved.setup.relaunch:
                ctx.check()
                rein.relaunch_app(device.serial, resolved.app)  # type: ignore[attr-defined]
            elif activate_app and resolved.app and hasattr(rein, "activate_app"):
                ctx.check()
                rein.activate_app(device.serial, resolved.app)  # type: ignore[attr-defined]
            if resolved.setup.open_url and hasattr(rein, "open_url"):
                ctx.check()
                rein.open_url(device.serial, resolved.setup.open_url)  # type: ignore[attr-defined]
        elif activate_app and resolved.app and hasattr(rein, "activate_app"):
            ctx.check()
            rein.activate_app(device.serial, resolved.app)  # type: ignore[attr-defined]

    def _execute_wait_for(
        self,
        ctx: _ReplayCtx,
        sc_step: ScenarioStep,
        obs: Observation,
    ) -> tuple[bool, Observation, str | None]:
        t0 = time.perf_counter()
        deadline = t0 + max(0.0, sc_step.timeout_sec)
        matched_wait = True
        wait_reason: str | None = None
        if sc_step.expect is not None:
            while True:
                ok_w, wait_reason = sc_step.expect.check(obs)
                if ok_w:
                    matched_wait = True
                    break
                if time.perf_counter() >= deadline:
                    matched_wait = False
                    break
                if sc_step.poll_interval_sec > 0:
                    with ctx.recorder.measure("waiting_ms"):
                        ctx.wait(min(sc_step.poll_interval_sec, max(0.0, deadline - time.perf_counter())))
                obs = ctx.observe()
        wait_ms = (time.perf_counter() - t0) * 1000.0
        if matched_wait:
            ctx.s0_steps += 1
            ctx.emit(
                intent=sc_step.intent or ctx.scenario.name,
                obs=obs,
                decision=StepDecision(
                    source="s0",
                    action=Action(kind="done", reason="s0 wait_for matched"),
                    latency_ms=wait_ms,
                ),
                save_audio_clip=sc_step.wants_audio_clip,
            )
            ctx.cached_obs = obs
            return True, obs, None
        return False, obs, f"wait_for_timeout({wait_reason})"

    def _execute_ai_assert(
        self,
        ctx: _ReplayCtx,
        sc_step: ScenarioStep,
        idx: int,
        obs: Observation,
        system2: VisualOracle | None,
    ) -> tuple[bool, str | None]:
        cfg = self.config
        intent = sc_step.intent or sc_step.prompt or ctx.scenario.name
        step_fp: str | None = None
        step_key = f"step_{idx}"
        skip_reason: str | None = None

        if cfg.ai_assert == "off":
            skip_reason = "ai_assert_skipped(off)"
        elif cfg.ai_assert == "diff":
            step_fp = compute_observation_fingerprint(obs)
            if ctx.baseline_store.get(ctx.scenario.name, step_key) == step_fp:
                skip_reason = "ai_assert_skipped(unchanged_baseline)"

        if skip_reason is not None:
            ctx.verification.skipped += 1
            ctx.s0_steps += 1
            ctx.emit(
                intent=intent,
                obs=obs,
                decision=StepDecision(
                    source="s0",
                    action=Action(kind="done", reason=skip_reason),
                    latency_ms=0.0,
                ),
            )
            if not ctx.scenario.authored:
                ctx.cached_obs = obs
            return True, None

        if not isinstance(system2, VisualOracle):
            raise StopExecution(Category.CONFIGURATION, "ai_assert_requires_system2")

        t0 = time.perf_counter()
        ctx.progress("inference.started")
        ctx.recorder.data.remote_calls += 1
        with ctx.recorder.measure("inference_ms"):
            try:
                passed_vis, vis_reason = system2.verify_visual(sc_step.prompt or intent, obs)
                if type(passed_vis) is not bool:
                    raise ValueError("Expected a boolean visual verdict")
            except StopExecution:
                raise
            except Exception as exc:
                raise StopExecution(Category.PROVIDER, "vision_error", str(provider_error(exc))) from exc
        ctx.progress("inference.finished")
        vis_ms = (time.perf_counter() - t0) * 1000.0
        ctx.s2_steps += 1
        ctx.emit(
            intent=intent,
            obs=obs,
            decision=StepDecision(
                source="s2",
                action=Action(kind="done" if passed_vis else "escalate", reason=vis_reason),
                s2_reasoning=vis_reason,
                latency_ms=vis_ms,
            ),
        )
        if not passed_vis:
            return False, f"ai_assert_failed:{vis_reason}"
        ctx.verification.passed += 1
        if cfg.ai_assert == "diff" and step_fp is not None:
            if ctx.control:
                ctx.control.baselines.append((ctx.baseline_store, ctx.scenario.name, step_key, step_fp))
            else:
                ctx.baseline_store.set(ctx.scenario.name, step_key, step_fp)
        if not ctx.scenario.authored:
            ctx.cached_obs = obs
        return True, None

    def _execute_step(self, ctx, step, obs, budget, local, remote):
        cfg = self.config
        start = time.perf_counter()
        obs, action, error = poll(ctx, step, obs, cfg)
        match_ms = (time.perf_counter() - start) * 1000
        if error:
            if (
                error.code != "target_missing"
                or cfg.fallback == "none"
                or cfg.read_only
                or not cfg.limits.allow
                or step.condition
                or step.action not in ("tap", "type")
            ):
                raise error
            obs, action = recover(cfg, ctx, step, obs, budget, local, remote)
            ctx.progress("recovery.finished")
        if denied := cfg.check_action(action, obs.elements):
            raise StopExecution(Category.POLICY, "read_only_blocked", denied)

        ctx.s0_steps += 1
        action_error = None
        if action.kind != "done":
            actual = action
            if step.secret:
                value = os.getenv(step.secret)
                if not value:
                    raise StopExecution(Category.CONFIGURATION, "secret_unavailable")
                actual = action.model_copy(update={"text": value})
            try:
                ctx.act(actual, obs.elements)
            except ReinError as exc:
                if exc.code in {"invalid_tap_position", "stale_target"}:
                    raise StopExecution(Category.INTERACTION, exc.code, exc.message) from exc
                action_error = "secret_action_failed" if ctx.sensitive else f"{exc.code}: {exc.message}"
        ctx.emit(
            intent=step.intent or ctx.scenario.name,
            obs=obs,
            decision=StepDecision(source="s0", action=action, latency_ms=match_ms),
            action_error=action_error,
            save_audio_clip=step.wants_audio_clip,
        )
        ctx.history.append(action.format_short())
        if action_error:
            raise StopExecution(
                Category.INTERACTION, "action_outcome_unknown", f"action_outcome_unknown: {action_error}"
            )
        if action.kind == "done":
            ctx.verification.passed += 1
            if not ctx.scenario.authored:
                ctx.cached_obs = obs
        elif step.expect or ctx.scenario.active_handlers:
            ctx.step_no += 1
            post = ctx.observe()
            if step.expect:
                ok, reason = step.expect.check(post)
                if not ok:
                    raise StopExecution(Category.VERIFICATION, "expect_failed", f"expect_failed:{reason}")
                ctx.verification.passed += 1
            ctx.cached_obs = post
            ctx.step_no -= 1

    def replay_scenario(
        self,
        scenario: Scenario,
        device: DeviceInfo,
        rein: DeviceDriver,
        *,
        vars_override: dict[str, str] | None = None,
        activate_app: bool = True,
        system1: System1 | None = None,
        system2: System2 | None = None,
        verifier: VisualOracle | None = None,
        trace_writer: TraceWriter | None = None,
        run_id: str | None = None,
        on_step: Callable[[TraceStep], None] | None = None,
        on_event: EventSink | None = None,
        control: ExecutionControl | None = None,
        budget: Budget | None = None,
    ) -> RunResult:
        """Replay a declarative `Scenario` (L0/L1/L3 verification + constrained recovery)."""
        cfg = self.config
        resolved = scenario.with_vars(vars_override)
        if not resolved.steps:
            raise ValueError("scenario.steps must not be empty")
        enabled = not cfg.read_only and bool(cfg.limits.allow)
        if enabled and cfg.fallback == "s1" and system1 is None:
            raise ValueError("fallback='s1' requires system1")
        if enabled and cfg.fallback == "s2" and system2 is None:
            raise ValueError("Missing recovery action provider.")
        if enabled and cfg.fallback == "hybrid" and (system1 is None or system2 is None):
            raise ValueError("fallback='hybrid' requires both system1 and system2")

        sensitive = preflight(resolved, cfg)
        if resolved.authored and resolved.platform and resolved.platform != device.platform:
            raise ValueError(f"Expected platform {resolved.platform}, found {device.platform}.")
        if sensitive:
            trace_writer = None
        budget = budget or Budget(cfg.limits)
        ctx = _ReplayCtx(
            run_id=run_id or generate_run_id(),
            scenario=resolved,
            device=device,
            rein=rein,
            baseline_store=BaselineStore(cfg.baseline_dir or (Path("runs") / ".baselines")),
            trace_writer=trace_writer,
            on_step=on_step,
            on_event=on_event,
            control=control,
        )
        ctx.sensitive = sensitive

        def protect(obs):
            if _is_lock_screen(obs):
                raise StopExecution(Category.DEVICE, "device_locked")
            if (
                cfg.detect_app_crash
                and resolved.app
                and obs.current_app
                and obs.current_app != resolved.app
                and obs.current_app.lower() in _HOME_SCREEN_APPS
            ):
                raise StopExecution(
                    Category.APPLICATION,
                    "app_crashed",
                    f"app_crashed(expected={resolved.app}, actual={obs.current_app})",
                )

        ctx.intercept = lambda obs: intercept(ctx, cfg, obs, protect)
        failure = None
        sc_step = None
        ctx.notify("run_started")
        ctx.boundary(0)
        try:
            if resolved.setup or (activate_app and resolved.app):
                with ctx.recorder.measure("action_ms"):
                    self._run_setup(resolved, device, rein, activate_app=activate_app, ctx=ctx)
            for idx, sc_step in enumerate(resolved.steps):
                ctx.begin_step(idx)
                if sc_step.at is not None:
                    # A previous assertion or a paused debug step may have left an old frame.
                    ctx.cached_obs = None
                obs = ctx.next_obs()
                if sc_step.action == "wait_for":
                    ok, obs, reason = self._execute_wait_for(ctx, sc_step, obs)
                    if not ok:
                        raise StopExecution(Category.VERIFICATION, "wait_for_timeout", reason)
                    ctx.verification.passed += 1
                elif sc_step.action == "ai_assert":
                    ok, reason = self._execute_ai_assert(ctx, sc_step, idx, obs, verifier or system2)
                    if not ok:
                        raise StopExecution(Category.VERIFICATION, "vision_failed", reason)
                else:
                    self._execute_step(ctx, sc_step, obs, budget, system1, system2)
        except (StopExecution, ReinError) as exc:
            error = device_error(exc) if isinstance(exc, ReinError) else exc
            if isinstance(exc, ReinError) and ctx.index is None:
                error = StopExecution(Category.DEVICE, "setup_failed", f"Device setup failed ({exc.code})")
            if sensitive:
                error = StopExecution(error.category, "secret_run_failed")
            failure = error.describe(
                None if sensitive else sc_step,
                ctx.index,
                recoverable=error.code == "target_missing" and not cfg.read_only and bool(cfg.limits.allow),
            )
            if error.category == Category.VERIFICATION or error.code == "vision_error":
                ctx.verification.failed += 1
        succeeded = failure is None
        failed_step = failure.step if failure else None
        failed_intent = sc_step.intent if failed_step and not sensitive else ""
        stop_reason = failure.message if failure else "completed"
        last_obs = None if sensitive else ctx.last_obs
        if not succeeded and last_obs is not None and ctx.last_emitted_step != ctx.step_no:
            ctx.emit(
                intent=failed_intent or resolved.name,
                obs=last_obs,
                decision=StepDecision(
                    source="s0",
                    action=Action(kind="escalate", reason=stop_reason),
                    latency_ms=0.0,
                ),
                action_error=stop_reason,
                save_audio_clip=True,
            )

        ctx.finish_step(succeeded)
        metrics = ctx.recorder.finish()
        if ctx.control and succeeded and not sensitive:
            ctx.control.final_preview(lambda: ctx._capture(ctx.step_no + 1, review=False))
        actual_texts = _summarize_actual_texts(last_obs) if (not succeeded and last_obs is not None) else []
        status = "failed" if failure else "recovered" if ctx.recovery.actions else "passed"
        result = RunResult(
            run_id=ctx.run_id,
            goal=resolved.name,
            mode="replay",
            succeeded=succeeded,
            status=status,
            stop_reason=stop_reason,
            steps=ctx.step_no,
            s0_steps=ctx.s0_steps,
            s1_steps=ctx.s1_steps,
            s2_steps=ctx.s2_steps,
            failure=failure,
            verification=ctx.verification,
            recovery=ctx.recovery,
            metrics=metrics,
            duration_sec=round(metrics.total_ms / 1000, 3),
            failed_step=failed_step,
            failed_source=source_label(sc_step) if failed_step else "",
            review_steps=[
                n for n, step in enumerate(resolved.steps, 1) if step.condition and step.condition.review
            ],
            evidence_suppressed=sensitive,
            interruptions=ctx.interruptions,
            failed_intent=failed_intent,
            actual_texts=actual_texts,
            device_info={
                "serial": device.serial,
                "platform": device.platform,
                "model": device.model,
                "screen_width": device.screen_width,
                "screen_height": device.screen_height,
            },
            trace_path=str(trace_writer.trace_path)
            if trace_writer and trace_writer.trace_path.is_file()
            else None,
        )
        result.quality = cfg.quality.evaluate(result)
        if trace_writer is not None:
            trace_writer.write_meta(result)
        ctx.notify("run_finished")
        return result


def replay_trace_file(
    trace_path: Path,
    device: DeviceInfo,
    rein: DeviceDriver,
    *,
    config: ReplayConfig | None = None,
    system1: System1 | None = None,
    system2: System2 | None = None,
    trace_writer: TraceWriter | None = None,
    run_id: str | None = None,
    on_step: Callable[[TraceStep], None] | None = None,
) -> RunResult:
    """Load `trace_path` and replay it with `Replayer`."""
    steps = load_trace_steps(trace_path)
    return Replayer(config).replay_steps(
        steps,
        device,
        rein,
        system1=system1,
        system2=system2,
        trace_writer=trace_writer,
        run_id=run_id,
        on_step=on_step,
    )
