"""Confidence-gated System 1 / System 2 router and control loop."""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from pydantic import BaseModel, Field

from autocruise.ai.protocols import System1, System2
from autocruise.ai.providers.weigh import parse_s1_choice
from autocruise.core.ids import generate_run_id
from autocruise.core.models import (
    Action,
    ActionOutcome,
    DeviceInfo,
    Element,
    Observation,
    RunMode,
    RunResult,
    S1Prediction,
    StepDecision,
    TraceStep,
)
from autocruise.devices.driver import DeviceDriver
from autocruise.devices.rein import ReinError
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.failures import StopExecution

_DIGITS_RE = re.compile(r"\d+")


def _structural_signature(elements: list[Element]) -> list[tuple]:
    """Digit-invariant structural signature of a screen's elements.

    Ignores volatile numbers (timers, clocks, viewer counts) while detecting
    real screen transitions, layout shifts, state toggles, and text changes.
    """
    sig: list[tuple] = []
    for el in elements:
        norm_text = _DIGITS_RE.sub("#", " ".join(el.text.split()))
        frame_key = (
            (
                round(el.frame.x / 4),
                round(el.frame.y / 4),
                round(el.frame.width / 4),
                round(el.frame.height / 4),
            )
            if el.frame is not None
            else None
        )
        sig.append(
            (
                el.role,
                el.type,
                el.id,
                norm_text,
                el.checked,
                el.selected,
                el.disabled,
                frame_key,
            )
        )
    return sig


def ui_structurally_changed(prev: list[Element], curr: list[Element]) -> bool:
    """Return True if the UI structure changed meaningfully between two observations."""
    return _structural_signature(prev) != _structural_signature(curr)


class RouterConfig(BaseModel):
    """Thresholds and safety limits for the autocruise control loop."""

    mode: RunMode = "hybrid"
    theta_done: float = Field(default=0.85, ge=0.0, le=1.0)
    theta_action: float = Field(default=0.80, ge=0.0, le=1.0)
    max_steps: int = Field(default=30, ge=1)
    stuck_threshold: int = Field(default=3, ge=2)


class Router:
    """Orchestrates Observe -> System 1 / System 2 -> Act -> Trace."""

    def __init__(self, config: RouterConfig | None = None) -> None:
        self.config = config or RouterConfig()

    def evaluate_s1(
        self,
        pred: S1Prediction,
        num_elements: int,
        recent_actions: list[Action],
        *,
        last_no_change_action: Action | None = None,
    ) -> tuple[Action | None, str | None]:
        """Gate a System 1 prediction.

        Returns `(action, None)` if System 1 is confident and safe to execute,
        or `(None, escalation_reason)` if the step should escalate to System 2.
        """
        cfg = self.config

        if pred.done_prob >= cfg.theta_done:
            return (
                Action(
                    kind="done",
                    reason=f"s1 done_prob={pred.done_prob:.2f}>={cfg.theta_done:.2f}",
                ),
                None,
            )

        if pred.action == "escalate":
            return None, "s1_requested_escalate"

        candidate = parse_s1_choice(pred.action)
        if candidate is None or candidate.kind == "escalate":
            return None, f"unsupported_s1_action({pred.action})"

        if pred.action_confidence < cfg.theta_action:
            return (
                None,
                f"low_action_confidence({pred.action_confidence:.2f}<{cfg.theta_action:.2f})",
            )

        if candidate.kind == "tap" and (
            num_elements <= 0 or candidate.target is None or not (0 <= candidate.target < num_elements)
        ):
            return (
                None,
                f"invalid_target({candidate.target}, elements={num_elements})",
            )

        if last_no_change_action is not None and candidate.signature() == last_no_change_action.signature():
            return None, f"no_ui_change_on_previous_action({candidate.format_short()})"

        if self._is_stuck(candidate, recent_actions):
            return None, f"stuck_repeated_action({candidate.format_short()})"

        return candidate, None

    def _is_stuck(self, candidate: Action, recent_actions: list[Action]) -> bool:
        needed = self.config.stuck_threshold - 1
        if needed <= 0 or len(recent_actions) < needed:
            return False
        sig = candidate.signature()
        return all(a.signature() == sig for a in recent_actions[-needed:])

    def run(
        self,
        goal: str,
        device: DeviceInfo,
        rein: DeviceDriver,
        *,
        system1: System1 | None = None,
        system2: System2 | None = None,
        trace_writer: TraceWriter | None = None,
        run_id: str | None = None,
        on_step: Callable[[TraceStep], None] | None = None,
    ) -> RunResult:
        """Run the control loop until done, escalated, or `max_steps` is reached."""
        cfg = self.config
        if cfg.mode in ("hybrid", "s1-only") and system1 is None:
            raise ValueError(f"mode={cfg.mode!r} requires system1")
        if cfg.mode in ("hybrid", "s2-only") and system2 is None:
            raise ValueError(f"mode={cfg.mode!r} requires system2")

        started = time.perf_counter()
        resolved_run_id = run_id or generate_run_id()
        history: list[str] = []
        recent_actions: list[Action] = []
        last_no_change_action: Action | None = None
        prev_elements: list[Element] | None = None
        prev_action: Action | None = None
        prev_changed_known: bool = False
        s1_steps = 0
        s2_steps = 0
        succeeded = False
        stop_reason = "max_steps"
        executed_steps = 0
        failure = None

        for step in range(1, cfg.max_steps + 1):
            executed_steps = step
            obs = rein.observe(device, step)

            # When `rein` did not supply `after.changed`, infer UI change from
            # consecutive observations using digit-invariant structural diff.
            if prev_elements is not None and prev_action is not None and not prev_changed_known:
                if not ui_structurally_changed(prev_elements, obs.elements):
                    last_no_change_action = prev_action
                else:
                    last_no_change_action = None

            try:
                decision = self.decide_step(
                    goal=goal,
                    obs=obs,
                    history=history,
                    recent_actions=recent_actions,
                    last_no_change_action=last_no_change_action,
                    system1=system1,
                    system2=system2,
                )

            except StopExecution as exc:
                failure = exc.describe(index=step - 1)
                stop_reason = str(exc)
                break
            if decision.source == "s1":
                s1_steps += 1
            else:
                s2_steps += 1

            action_error: str | None = None
            outcome: ActionOutcome | None = None
            if decision.action.kind not in ("done", "escalate"):
                try:
                    outcome = rein.act(device, decision.action, obs.elements)
                except ReinError as exc:
                    action_error = f"{exc.code}: {exc.message}"

            if outcome is not None and outcome.changed is not None:
                prev_changed_known = True
                last_no_change_action = decision.action if outcome.changed is False else None
            else:
                prev_changed_known = False
                last_no_change_action = None
            prev_elements = obs.elements
            prev_action = decision.action

            image_rel = f"frames/{step:04d}.jpg"
            trace_step = TraceStep(
                run_id=resolved_run_id,
                step=step,
                goal=goal,
                platform=device.platform,
                current_app=obs.current_app,
                image=image_rel,
                elements=obs.elements,
                decision=decision,
                audio=obs.audio,
                ui_changed=outcome.changed if outcome is not None else None,
                action_error=action_error,
            )

            if trace_writer is not None:
                trace_step = trace_writer.write_step(
                    trace_step,
                    obs.screenshot_bytes,
                    audio_wav_bytes=obs.audio_wav_bytes(),
                )
            if on_step is not None:
                on_step(trace_step)

            history.append(decision.action.format_short())
            recent_actions.append(decision.action)

            if decision.action.kind == "done":
                succeeded = True
                stop_reason = "done"
                break
            if decision.action.kind == "escalate":
                succeeded = False
                stop_reason = "escalated"
                break

        result = RunResult(
            run_id=resolved_run_id,
            goal=goal,
            mode=cfg.mode,
            succeeded=succeeded,
            status="passed" if succeeded else "failed",
            duration_sec=time.perf_counter() - started,
            stop_reason=stop_reason,
            steps=executed_steps,
            failure=failure,
            s1_steps=s1_steps,
            s2_steps=s2_steps,
            trace_path=str(trace_writer.trace_path) if trace_writer is not None else None,
        )
        if trace_writer is not None:
            trace_writer.write_meta(result)
        return result

    def decide_step(
        self,
        *,
        goal: str,
        obs: Observation,
        history: list[str],
        recent_actions: list[Action],
        last_no_change_action: Action | None,
        system1: System1 | None,
        system2: System2 | None,
    ) -> StepDecision:
        mode = self.config.mode

        if mode == "s2-only":
            assert system2 is not None
            t0 = time.perf_counter()
            action = system2.decide(goal, obs, history, s1_hint=None)
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return StepDecision(source="s2", action=action, latency_ms=latency_ms)

        assert system1 is not None
        pred = system1.predict(goal, obs, history)

        if mode == "s1-only":
            if pred.done_prob >= self.config.theta_done:
                action = Action(kind="done", reason=f"s1 done_prob={pred.done_prob:.2f}")
            elif pred.action == "escalate":
                action = Action(kind="escalate", reason="s1_requested_escalate")
            else:
                parsed = parse_s1_choice(pred.action)
                if parsed is None:
                    action = Action(kind="escalate", reason=f"unsupported_s1_action({pred.action})")
                elif parsed.kind == "tap" and (
                    parsed.target is None or not (0 <= parsed.target < len(obs.elements))
                ):
                    action = Action(kind="escalate", reason="invalid_target")
                else:
                    action = parsed
            return StepDecision(
                source="s1",
                action=action,
                s1=pred,
                latency_ms=pred.latency_ms,
            )

        # hybrid mode
        accepted, reason = self.evaluate_s1(
            pred,
            len(obs.elements),
            recent_actions,
            last_no_change_action=last_no_change_action,
        )
        if accepted is not None:
            return StepDecision(
                source="s1",
                action=accepted,
                s1=pred,
                latency_ms=pred.latency_ms,
            )

        assert system2 is not None
        t0 = time.perf_counter()
        action = system2.decide(goal, obs, history, s1_hint=pred)
        s2_ms = (time.perf_counter() - t0) * 1000.0
        return StepDecision(
            source="s2",
            action=action,
            s1=pred,
            escalation_reason=reason,
            latency_ms=pred.latency_ms + s2_ms,
        )
