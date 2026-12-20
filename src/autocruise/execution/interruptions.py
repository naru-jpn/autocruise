"""Synchronous interruption handling at observation boundaries."""

import os
import time
from pathlib import Path

from autocruise.core.models import Category, Interruption, StepDecision
from autocruise.devices.rein import ReinError
from autocruise.execution.failures import StopExecution
from autocruise.scenarios.loader import lower
from autocruise.scenarios.resolver import resolve_step
from autocruise.scenarios.spec import seconds


class ReadinessError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def preflight(scenario, cfg, triage=False):
    sensitive = False
    for step in scenario.steps:
        if step.secret:
            sensitive = True
            if not os.getenv(step.secret):
                raise ReadinessError("secret.missing", f"Missing secret environment variable {step.secret}")
        if step.condition and step.condition.hold:
            timeout = seconds(step.timeout) if step.timeout else cfg.step_wait_sec
            if seconds(step.condition.hold) > timeout:
                raise ReadinessError(
                    "expect.hold", f"{step.origin} step {step.position + 1}: 'for' exceeds timeout."
                )
    if sensitive and (cfg.fallback != "none" or cfg.ai_assert != "off" or triage):
        raise ReadinessError(
            "secret.policy", "Secret input requires recovery and AI checks off, without triage."
        )
    return sensitive


def poll(ctx, step, obs, cfg, *, inside=False, deadline=None):
    """Use one observation for the whole condition. Interruptions reset continuous matches."""
    start = time.monotonic()
    timeout = seconds(step.timeout) if step.timeout else cfg.step_wait_sec
    end = start + timeout
    if deadline is not None:
        end = min(end, deadline)
    hold = seconds(step.condition.hold) if step.condition and step.condition.hold else 0

    def timed_out(reason):
        if reason.code in {"target_missing", "target_disabled", "expect_failed"} and end > start:
            return StopExecution(reason.category, reason.code, f"{reason} Timeout: {end - start:g}s.")
        return reason

    since = None
    count = len(ctx.interruptions)
    while True:
        now = time.monotonic()
        if len(ctx.interruptions) != count:
            since = None
            count = len(ctx.interruptions)
        action, reason = resolve_step(
            step, obs, strict_locators=cfg.strict_locators or ctx.scenario.strict_locators
        )
        if action:
            if since is None:
                since = now
            if now - since >= hold:
                return obs, action, None
            reason = StopExecution(
                Category.VERIFICATION,
                "condition_not_stable",
                f"The condition did not stay true for {hold:g} seconds.",
            )
        else:
            since = None
            if reason.code not in {"expect_failed", "guard_failed", "target_missing", "target_disabled"}:
                return obs, None, reason
        if now >= end:
            return obs, None, timed_out(reason)
        delay = min(cfg.step_poll_interval_sec, end - now)
        if since is not None:
            delay = min(delay, max(0, since + hold - now))
        if delay:
            with ctx.recorder.measure("waiting_ms"):
                ctx.wait(delay, time.sleep)
        obs = ctx.raw_observe() if inside else ctx.observe()
        if time.monotonic() > end:
            if len(ctx.interruptions) != count:
                return obs, None, StopExecution(Category.INTERRUPTION, "timeout_during_interruption")
            if reason.code == "target_missing":
                # Never propose recovery based on a stale missing-target observation.
                _, reason = resolve_step(step, obs)
                if reason is None:
                    reason = StopExecution(
                        Category.INTERACTION,
                        "target_timeout",
                        "The target appeared after the timeout. Increase the step timeout.",
                    )
            return obs, None, timed_out(reason)


def intercept(ctx, cfg, obs, protect):
    while True:
        protect(obs)
        handler = next((h for h in ctx.scenario.active_handlers if h.when.check(obs)[0]), None)
        if not handler:
            return obs
        if (
            len(ctx.interruptions) >= 10
            or sum(i.name == handler.name for i in ctx.interruptions) >= handler.limit
        ):
            raise StopExecution(Category.INTERRUPTION, "handler_limit", f"handler_limit: {handler.name}")
        ctx.progress("handler.detected")
        ctx.recorder.data.handlers += 1
        with ctx.recorder.measure("handler_ms"):
            _handle(ctx, cfg, obs, protect, handler)
        ctx.progress("handler.finished")
        obs = ctx.last_obs


def _handle(ctx, cfg, obs, protect, handler):
    event = Interruption(name=handler.name, step=(ctx.index or 0) + 1)
    ctx.interruptions.append(event)
    ctx.handler = handler.name
    started = time.monotonic()
    deadline = started + seconds(handler.timeout)
    try:
        if handler.fail:
            raise StopExecution(
                Category.INTERRUPTION, "handler_failed", f"handler_failed: {handler.name}: {handler.fail}"
            )
        for pos, verb in enumerate(handler.steps):
            step = lower(verb, handler.name, pos)
            obs, action, reason = poll(ctx, step, obs, cfg, inside=True, deadline=deadline)
            protect(obs)
            if time.monotonic() >= deadline:
                raise StopExecution(
                    Category.INTERRUPTION, "handler_timeout", f"handler_timeout: {handler.name}"
                )
            if action is None:
                raise StopExecution(
                    Category.INTERRUPTION, "handler_failed", f"handler_failed: {handler.name}: {reason}"
                )
            denied = cfg.check_action(action, obs.elements)
            if denied:
                raise StopExecution(
                    Category.INTERRUPTION, "handler_blocked", f"handler_blocked: {handler.name}: {denied}"
                )
            if action.kind != "done":
                ctx.act(action, obs.elements)
            ctx.s0_steps += 1
            ctx.emit(
                intent=step.intent or handler.name,
                obs=obs,
                decision=StepDecision(source="s0", action=action),
            )
            ctx.step_no += 1
            if action.kind != "done":
                obs = ctx.raw_observe(review=True)
        protect(obs)
        if time.monotonic() > deadline:
            raise StopExecution(Category.INTERRUPTION, "handler_timeout", f"handler_timeout: {handler.name}")
        if handler.when.check(obs)[0]:
            raise StopExecution(
                Category.INTERRUPTION, "handler_unresolved", f"handler_unresolved: {handler.name}"
            )
        event.resolved = True
    except ReinError as exc:
        raise StopExecution(
            Category.INTERRUPTION, "handler_error", f"handler_error: {handler.name}: {exc.code}"
        ) from exc
    finally:
        event.duration_sec = round(time.monotonic() - started, 3)
        ctx.handler = None


def source_label(step):
    return f"{Path(step.origin).name}:{step.position + 1}" if step.origin else ""
