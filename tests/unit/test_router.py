"""Unit tests for `autocruise.ai.router`."""

from __future__ import annotations

from pathlib import Path

import pytest

from autocruise.ai.router import Router, RouterConfig
from autocruise.core.models import (
    Action,
    ActionOutcome,
    DeviceInfo,
    Element,
    Observation,
    S1Prediction,
)
from autocruise.devices.rein import ReinError
from autocruise.evidence.store import load_trace_steps
from autocruise.evidence.trace import TraceWriter


class FakeRein:
    def __init__(
        self,
        observations: list[Observation],
        *,
        outcomes: list[ActionOutcome | None] | None = None,
        fail_on_step: int | None = None,
    ) -> None:
        self._observations = observations
        self._outcomes = outcomes or []
        self._fail_on_step = fail_on_step
        self.executed: list[Action] = []

    def observe(self, device: DeviceInfo, step: int) -> Observation:
        idx = min(step - 1, len(self._observations) - 1)
        return self._observations[idx].model_copy(update={"step": step})

    def act(
        self,
        device: DeviceInfo,
        action: Action,
        elements: list[Element],
    ) -> ActionOutcome | None:
        self.executed.append(action)
        if self._fail_on_step is not None and len(self.executed) == self._fail_on_step:
            raise ReinError("element disappeared", status_code=404, code="not_found")
        if self._outcomes:
            idx = min(len(self.executed) - 1, len(self._outcomes) - 1)
            return self._outcomes[idx]
        return None


class FakeS1:
    def __init__(self, predictions: list[S1Prediction]) -> None:
        self._predictions = list(predictions)
        self.calls = 0

    def predict(
        self,
        goal: str,
        obs: Observation,
        history: list[str] | None = None,
    ) -> S1Prediction:
        pred = self._predictions[min(self.calls, len(self._predictions) - 1)]
        self.calls += 1
        return pred


class FakeS2:
    def __init__(self, actions: list[Action]) -> None:
        self._actions = list(actions)
        self.calls = 0
        self.hints: list[S1Prediction | None] = []

    def decide(
        self,
        goal: str,
        obs: Observation,
        history: list[str],
        s1_hint: S1Prediction | None = None,
    ) -> Action:
        self.hints.append(s1_hint)
        act = self._actions[min(self.calls, len(self._actions) - 1)]
        self.calls += 1
        return act


def _sample_obs() -> Observation:
    return Observation(
        step=1,
        platform="android",
        elements=[
            Element(index=0, role="tap", text="Network"),
            Element(index=1, role="toggle", text="Wi-Fi"),
        ],
        screenshot_bytes=b"JPEG",
    )


def test_evaluate_s1_gates() -> None:
    router = Router(
        RouterConfig(
            theta_done=0.85,
            theta_action=0.80,
            stuck_threshold=3,
        )
    )

    # Done gate
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.90, action="tap:0", action_confidence=0.5), 2, []
    )
    assert act is not None and act.kind == "done" and reason is None

    # Explicit escalate
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.1, action="escalate", action_confidence=0.99), 2, []
    )
    assert act is None and reason == "s1_requested_escalate"

    # Low action confidence
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.1, action="scroll_down", action_confidence=0.60), 2, []
    )
    assert act is None and reason is not None and "low_action_confidence" in reason

    # Low confidence on unified tap choice
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.1, action="tap:0", action_confidence=0.50), 2, []
    )
    assert act is None and reason is not None and "low_action_confidence" in reason

    # Out-of-range target
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.1, action="tap:5", action_confidence=0.95), 2, []
    )
    assert act is None and reason is not None and "invalid_target" in reason

    # Stuck detection (3rd consecutive identical action escalates)
    recent = [Action(kind="tap", target=0), Action(kind="tap", target=0)]
    act, reason = router.evaluate_s1(
        S1Prediction(done_prob=0.1, action="tap:0", action_confidence=0.95),
        2,
        recent,
    )
    assert act is None and reason is not None and "stuck_repeated_action" in reason


def test_hybrid_run_escalates_on_low_confidence_and_writes_trace(tmp_path: Path) -> None:
    device = DeviceInfo(serial="emu-1", platform="android")
    rein = FakeRein([_sample_obs()])
    s1 = FakeS1(
        [
            # Step 1: high-confidence tap:0 -> S1
            S1Prediction(done_prob=0.05, action="tap:0", action_confidence=0.95),
            # Step 2: low confidence -> escalate to S2
            S1Prediction(done_prob=0.10, action="tap:1", action_confidence=0.55),
            # Step 3: done_prob >= theta_done -> S1 done
            S1Prediction(done_prob=0.92, action="tap:0", action_confidence=0.50),
        ]
    )
    s2 = FakeS2([Action(kind="tap", target=1, reason="toggle wifi")])
    writer = TraceWriter(tmp_path / "run01")

    router = Router(RouterConfig(mode="hybrid", max_steps=10))
    result = router.run(
        "Turn on Wi-Fi",
        device,
        rein,
        system1=s1,
        system2=s2,
        trace_writer=writer,
        run_id="run01",
    )

    assert result.succeeded is True
    assert result.stop_reason == "done"
    assert result.steps == 3
    assert result.s1_steps == 2
    assert result.s2_steps == 1
    assert [a.format_short() for a in rein.executed] == ["tap[0]", "tap[1]"]
    assert s2.calls == 1
    assert s2.hints[0] is not None

    steps = load_trace_steps(writer.trace_path)
    assert len(steps) == 3
    assert steps[0].decision.source == "s1"
    assert steps[1].decision.source == "s2"
    assert steps[1].decision.escalation_reason is not None
    assert steps[2].decision.action.kind == "done"
    assert (tmp_path / "run01" / "frames" / "0001.jpg").is_file()


def test_s2_only_mode_and_max_steps() -> None:
    device = DeviceInfo(serial="emu-1", platform="android")
    rein = FakeRein([_sample_obs()], fail_on_step=1)
    s2 = FakeS2([Action(kind="scroll_down"), Action(kind="scroll_down")])

    router = Router(RouterConfig(mode="s2-only", max_steps=2))
    result = router.run("Scroll forever", device, rein, system2=s2)

    assert result.succeeded is False
    assert result.stop_reason == "max_steps"
    assert result.steps == 2
    assert result.s1_steps == 0
    assert result.s2_steps == 2


def test_s1_only_mode_stops_on_escalate() -> None:
    device = DeviceInfo(serial="emu-1", platform="android")
    rein = FakeRein([_sample_obs()])
    s1 = FakeS1([S1Prediction(done_prob=0.1, action="escalate", action_confidence=0.9)])

    router = Router(RouterConfig(mode="s1-only", max_steps=5))
    result = router.run("Needs typing", device, rein, system1=s1)

    assert result.succeeded is False
    assert result.stop_reason == "escalated"
    assert result.steps == 1


def test_router_validates_required_systems() -> None:
    device = DeviceInfo(serial="emu-1", platform="android")
    rein = FakeRein([_sample_obs()])
    with pytest.raises(ValueError):
        Router(RouterConfig(mode="hybrid")).run("goal", device, rein, system1=None, system2=None)


def test_hybrid_escalates_immediately_after_no_ui_change(tmp_path: Path) -> None:
    device = DeviceInfo(serial="emu-1", platform="android")
    obs = _sample_obs().model_copy(update={"current_app": "com.android.settings"})
    rein = FakeRein(
        [obs],
        outcomes=[
            ActionOutcome(stable=True, changed=False, current_app="com.android.settings"),
            ActionOutcome(stable=True, changed=True, current_app="com.android.settings"),
        ],
    )
    # S1 keeps trying tap[0] with high confidence; step 1 has changed=False, so step 2 must escalate to S2 immediately
    s1 = FakeS1(
        [
            S1Prediction(done_prob=0.05, action="tap:0", action_confidence=0.95),
            S1Prediction(done_prob=0.05, action="tap:0", action_confidence=0.95),
            S1Prediction(done_prob=0.95, action="tap:0", action_confidence=0.5),
        ]
    )
    s2 = FakeS2([Action(kind="scroll_down", reason="unstick")])
    writer = TraceWriter(tmp_path / "run_nochange")

    result = Router(RouterConfig(mode="hybrid", stuck_threshold=5)).run(
        "Turn on Wi-Fi",
        device,
        rein,
        system1=s1,
        system2=s2,
        trace_writer=writer,
        run_id="run_nochange",
    )

    assert result.succeeded is True
    assert s2.calls == 1
    steps = load_trace_steps(writer.trace_path)
    assert steps[0].ui_changed is False
    assert steps[0].current_app == "com.android.settings"
    assert steps[1].decision.source == "s2"
    assert "no_ui_change_on_previous_action" in (steps[1].decision.escalation_reason or "")
    assert steps[1].ui_changed is True


def test_structural_diff_ignores_ticking_timer_and_escalates() -> None:
    """Even when rein returns outcome=None (wait_after=False), consecutive observe diff catches no-change."""
    obs1 = Observation(
        step=1,
        platform="ios",
        elements=[Element(index=0, role="tap", text="06:22:57 Live 449 views")],
        screenshot_bytes=b"JPG",
    )
    obs2 = Observation(
        step=2,
        platform="ios",
        elements=[Element(index=0, role="tap", text="06:22:58 Live 450 views")],
        screenshot_bytes=b"JPG",
    )
    device = DeviceInfo(serial="ios-1", platform="ios")
    rein = FakeRein([obs1, obs2])  # outcomes=None (wait_after=False)
    s1 = FakeS1(
        [
            S1Prediction(done_prob=0.1, action="tap:0", action_confidence=0.95),
            S1Prediction(done_prob=0.1, action="tap:0", action_confidence=0.95),
            S1Prediction(done_prob=0.95, action="tap:0", action_confidence=0.5),
        ]
    )
    s2 = FakeS2([Action(kind="done", reason="already done")])

    result = Router(RouterConfig(mode="hybrid", stuck_threshold=5)).run(
        "Check live", device, rein, system1=s1, system2=s2
    )
    assert result.succeeded is True
    assert s2.calls == 1
