"""Propose limited actions, then resolve the original operation deterministically."""

from __future__ import annotations

import time

from autocruise.ai.router import Router, RouterConfig, ui_structurally_changed
from autocruise.core.models import Action, Category, Observation, StepDecision
from autocruise.devices.rein import ReinError
from autocruise.execution.budget import Budget
from autocruise.execution.control import ExecutionCancelled
from autocruise.execution.failures import StopExecution, provider_error
from autocruise.execution.policy import ReplayConfig, recovery_permission
from autocruise.execution.session import _ReplayCtx
from autocruise.scenarios.models import ScenarioStep
from autocruise.scenarios.resolver import resolve_step


def _propose(ctx, cfg, obs, step, local, remote, deadline):
    router = Router(RouterConfig(theta_action=cfg.theta_action, theta_done=cfg.theta_done))
    locator = step.locator.model_dump(exclude_defaults=True, exclude={"frame"})
    goal = (
        f"Reveal {locator}. Only suggest scrolling or dismissing a dialog. Do not perform the target action."
    )
    choices = []
    if "scroll" in cfg.limits.allow:
        choices.extend([{"value": "scroll_up"}, {"value": "scroll_down"}])
    if "dismiss" in cfg.limits.allow:
        for el in obs.elements:
            if el.parent_index is not None and not recovery_permission(
                cfg, Action(kind="tap", target=el.index), obs.elements
            ):
                choices.append({"value": f"tap:{el.index}", "description": "Dismiss the dialog"})
    if not choices:
        raise StopExecution(Category.POLICY, "no_allowed_recovery")
    choices.append({"value": "escalate"})
    started = time.perf_counter()
    with ctx.recorder.measure("inference_ms"):
        try:
            prediction = action = reason = None
            source = "s1"
            if cfg.fallback != "s2":
                left = Budget.remaining(deadline)
                ctx.recorder.data.weigh_calls += 1
                ctx.recovery.model_calls += 1
                ctx.progress("inference.started")
                prediction = local.predict(goal, obs, ctx.history, timeout=left, choices=choices)
                Budget.remaining(deadline)
                ctx.progress("inference.finished")
                action, reason = router.evaluate_s1(prediction, len(obs.elements), [])
            if action is None and cfg.fallback in ("hybrid", "s2"):
                left = Budget.remaining(deadline)
                ctx.recorder.data.remote_calls += 1
                ctx.recovery.model_calls += 1
                source = "s2"
                ctx.progress("inference.started")
                action = remote.decide(
                    goal,
                    obs,
                    ctx.history,
                    s1_hint=prediction,
                    timeout=left,
                    allowed=[c["value"] for c in choices],
                )
                ctx.progress("inference.finished")
            Budget.remaining(deadline)
        except (StopExecution, ExecutionCancelled):
            raise
        except Exception as exc:
            Budget.remaining(deadline)
            raise provider_error(exc) from exc
    if action is None:
        raise StopExecution(Category.RECOVERY, "no_safe_proposal", reason)
    return StepDecision(
        source=source,
        action=action,
        s1=prediction,
        escalation_reason="replay_recovery",
        latency_ms=(time.perf_counter() - started) * 1000,
    )


def _resolve(cfg, ctx, step, obs):
    action, error = resolve_step(
        step, obs, strict_locators=cfg.strict_locators or ctx.scenario.strict_locators
    )
    if error and error.code != "target_missing":
        raise error
    return action


def recover(
    cfg: ReplayConfig, ctx: _ReplayCtx, step: ScenarioStep, obs: Observation, budget: Budget, local, remote
):
    """Return only an observation and a resolved original action. Never advance the scenario."""
    if (
        cfg.read_only
        or cfg.fallback == "none"
        or not cfg.limits.allow
        or step.action not in ("tap", "type")
        or not step.locator
    ):
        raise StopExecution(Category.POLICY, "recovery_disabled")
    expected = ctx.scenario.app or obs.current_app
    initial_review = ctx.can_review
    while True:
        ctx.progress("recovery.started")
        with budget.attempt(ctx.index, ctx.recovery) as (state, deadline):
            while True:
                budget.check_actions(state)
                if expected and obs.current_app != expected:
                    raise StopExecution(Category.APPLICATION, "unexpected_app")
                if initial_review:
                    initial_review = False
                    obs = ctx.observe(review=True)
                    budget.remaining(deadline)
                    if expected and obs.current_app != expected:
                        raise StopExecution(Category.APPLICATION, "unexpected_app")
                    if original := _resolve(cfg, ctx, step, obs):
                        return obs, original
                decision = _propose(ctx, cfg, obs, step, local, remote, deadline)
                action = decision.action
                denied = recovery_permission(cfg, action, obs.elements)
                if denied:
                    if (
                        action.kind == "tap"
                        and action.target is not None
                        and 0 <= action.target < len(obs.elements)
                        and not any(el.role in {"dialog", "alert", "modal"} for el in obs.elements)
                    ):
                        candidate = obs.elements[action.target]
                        if (
                            candidate.id
                            and not candidate.disabled
                            and sum(el.id == candidate.id for el in obs.elements) == 1
                        ):
                            ctx.recovery.suggested_locator = {"id": candidate.id}
                    ctx.emit(intent=step.intent, obs=obs, decision=decision, action_error=denied)
                    raise StopExecution(
                        Category.POLICY, "recovery_blocked", f"Recovery rejected: {denied} ({action.kind})"
                    )

                # The UI may change while a model is thinking.
                handlers = len(ctx.interruptions)
                before = ctx.observe(review=True)
                budget.remaining(deadline)
                if before.current_app != obs.current_app:
                    raise StopExecution(Category.APPLICATION, "unexpected_app")
                if original := _resolve(cfg, ctx, step, before):
                    return before, original
                if (
                    before.elements != obs.elements
                    or before.hierarchy != obs.hierarchy
                    or before.fresh != obs.fresh
                    or len(ctx.interruptions) != handlers
                ):
                    obs = before
                    break
                signature = action.signature()
                if signature in state.seen:
                    raise StopExecution(Category.RECOVERY, "repeated_action")
                state.seen.add(signature)
                budget.remaining(deadline)
                state.actions += 1
                budget.actions += 1
                try:
                    elements = before.elements
                    if action.kind == "tap":
                        # Force a selector lookup instead of a potentially stale coordinate tap.
                        elements = list(elements)
                        elements[action.target] = elements[action.target].model_copy(update={"frame": None})
                    ctx.act(action, elements)
                except ReinError as exc:
                    ctx.emit(
                        intent=step.intent,
                        obs=before,
                        decision=decision,
                        action_error="action_outcome_unknown",
                    )
                    raise StopExecution(Category.INTERACTION, "action_outcome_unknown") from exc
                ctx.recovery.actions += 1
                if decision.source == "s1":
                    ctx.s1_steps += 1
                else:
                    ctx.s2_steps += 1
                ctx.emit(intent=step.intent, obs=before, decision=decision)
                ctx.history.append(action.format_short())
                ctx.step_no += 1
                budget.remaining(deadline)
                obs = ctx.observe(review=True)
                budget.remaining(deadline)
                if obs.current_app != before.current_app:
                    raise StopExecution(Category.APPLICATION, "unexpected_app")
                if original := _resolve(cfg, ctx, step, obs):
                    return obs, original
                if not ui_structurally_changed(before.elements, obs.elements):
                    raise StopExecution(Category.RECOVERY, "recovery_stuck")
