"""Unit tests for `autocruise.execution.replay` (System 0 replay + bounded S1/S2 healing)."""

from __future__ import annotations

from pathlib import Path

from autocruise.core.models import (
    Action,
    DeviceInfo,
    Element,
    Frame,
    Observation,
    S1Prediction,
    StepDecision,
    TraceStep,
)
from autocruise.evidence.store import load_trace_steps
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.resolver import (
    match_recorded_element,
    resolve_s0_action,
    screen_anchor_overlap,
)


class _FakeRein:
    def __init__(self, observations: list[Observation]) -> None:
        self._observations = observations
        self._obs_idx = 0
        self.executed: list[Action] = []

    def observe(self, device: DeviceInfo, step: int) -> Observation:
        idx = min(self._obs_idx, len(self._observations) - 1)
        self._obs_idx += 1
        return self._observations[idx].model_copy(update={"step": step})

    def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
        self.executed.append(action)


class _FakeS1:
    def __init__(self, predictions: list[S1Prediction]) -> None:
        self._preds = predictions
        self.calls = 0

    def predict(
        self, goal: str, obs: Observation, history=None, *, timeout=None, choices=None
    ) -> S1Prediction:
        p = self._preds[min(self.calls, len(self._preds) - 1)]
        self.calls += 1
        return p


class _FakeS2:
    def __init__(self, actions: list[Action]) -> None:
        self._actions = actions
        self.calls = 0

    def decide(self, goal: str, obs: Observation, history, s1_hint=None) -> Action:
        a = self._actions[min(self.calls, len(self._actions) - 1)]
        self.calls += 1
        return a


def _step(
    step_no: int,
    elements: list[Element],
    action: Action,
    *,
    current_app: str = "com.example.tasks",
) -> TraceStep:
    return TraceStep(
        run_id="rec01",
        step=step_no,
        goal="イベントを開く",
        platform="ios",
        current_app=current_app,
        image=f"frames/{step_no:04d}.jpg",
        elements=elements,
        context="Goal: イベントを開く",
        decision=StepDecision(source="s1", action=action),
    )


def test_match_recorded_element_ranking_and_rebind() -> None:
    rec = Element(
        index=5,
        role="tap",
        text="イベント",
        selector='text="イベント"',
        frame=Frame(x=300, y=770, width=70, height=50),
    )
    # Two elements share text "イベント": one at top (y=157), one at bottom tab (y=773) at a NEW index (17)
    current = [
        Element(
            index=2,
            role="tap",
            text="イベント",
            frame=Frame(x=10, y=157, width=70, height=20),
        ),
        Element(
            index=17,
            role="tap",
            text="イベント",
            frame=Frame(x=294, y=773, width=70, height=50),
        ),
    ]
    matched = match_recorded_element(rec, current)
    assert matched is not None
    assert matched.index == 17  # picks nearest frame even though index shifted 5 -> 17


def test_tap_xy_blocked_on_unexpected_popup() -> None:
    rec_step = _step(
        1,
        [
            Element(index=0, role="text", text="おすすめ"),
            Element(index=1, role="text", text="まいにち配信"),
            Element(index=2, role="tap", text="ライブゲーム"),
        ],
        Action(kind="tap_xy", x=248, y=75),
    )
    # Same screen with updated timer -> allowed
    obs_ok = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[
            Element(index=0, role="text", text="09:10"),
            Element(index=1, role="text", text="おすすめ"),
            Element(index=2, role="text", text="まいにち配信"),
            Element(index=3, role="tap", text="ライブゲーム"),
        ],
        screenshot_bytes=b"JPG",
    )
    act, reason = resolve_s0_action(rec_step, obs_ok, min_anchor_overlap=0.5)
    assert act is not None and act.kind == "tap_xy" and reason is None

    # Unexpected popup -> anchor overlap drops to 0.0 -> blocked!
    obs_popup = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[
            Element(index=0, role="text", text="お知らせキャンペーン"),
            Element(index=1, role="tap", text="閉じる", parent_index=0, selector="close"),
        ],
        screenshot_bytes=b"JPG",
    )
    assert screen_anchor_overlap(rec_step, obs_popup) == 0.0
    act2, reason2 = resolve_s0_action(rec_step, obs_popup, min_anchor_overlap=0.5)
    assert act2 is None and reason2 is not None and "screen_anchor_mismatch" in reason2


def test_strict_replay_succeeds_with_zero_model_calls(tmp_path: Path) -> None:
    home_els = [
        Element(index=0, role="text", text="おすすめ"),
        Element(index=1, role="tap", text="イベント", frame=Frame(x=300, y=770, width=70, height=50)),
    ]
    events_els = [
        Element(index=0, role="text", text="イベント"),
        Element(index=1, role="tap", text="ランキング"),
    ]
    recorded = [
        _step(1, home_els, Action(kind="tap", target=1)),
        _step(2, events_els, Action(kind="done")),
    ]

    # Live run has shifted indices (event tab moved from index 1 -> index 2)
    live_obs = [
        Observation(
            step=1,
            current_app="com.example.tasks",
            elements=[
                Element(index=0, role="text", text="09:12"),
                Element(index=1, role="text", text="おすすめ"),
                Element(index=2, role="tap", text="イベント", frame=Frame(x=300, y=770, width=70, height=50)),
            ],
            screenshot_bytes=b"IMG1",
        ),
        Observation(
            step=2,
            current_app="com.example.tasks",
            elements=events_els,
            screenshot_bytes=b"IMG2",
        ),
    ]
    rein = _FakeRein(live_obs)
    writer = TraceWriter(tmp_path / "replayed")
    res = Replayer(ReplayConfig(fallback="none")).replay_steps(
        recorded,
        DeviceInfo(serial="ios-1", platform="ios"),
        rein,
        trace_writer=writer,
        run_id="rep01",
    )

    assert res.succeeded is True
    assert res.s0_steps == 2
    assert res.s1_steps == 0
    assert res.s2_steps == 0
    assert res.recovery.actions == 0
    assert rein.executed[0].target == 2  # rebound from 1 -> 2!
    saved = load_trace_steps(writer.trace_path)
    assert [s.decision.source for s in saved] == ["s0", "s0"]


def test_self_healing_dismisses_popup_and_resyncs_to_s0(tmp_path: Path) -> None:
    home_els = [
        Element(index=0, role="text", text="おすすめ"),
        Element(index=1, role="tap", text="イベント", frame=Frame(x=300, y=770, width=70, height=50)),
    ]
    events_els = [
        Element(index=0, role="text", text="イベント"),
        Element(index=1, role="tap", text="ランキング"),
    ]
    recorded = [
        _step(1, home_els, Action(kind="tap", target=1)),
        _step(2, events_els, Action(kind="done")),
    ]

    popup_obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[
            Element(index=0, role="dialog", text="限定キャンペーン"),
            Element(index=1, role="tap", text="閉じる", parent_index=0, selector="close"),
        ],
        screenshot_bytes=b"POPUP",
    )
    home_obs = Observation(
        step=2,
        current_app="com.example.tasks",
        elements=home_els,
        screenshot_bytes=b"HOME",
    )
    events_obs = Observation(
        step=3,
        current_app="com.example.tasks",
        elements=events_els,
        screenshot_bytes=b"EVENTS",
    )

    rein = _FakeRein([popup_obs, popup_obs, home_obs, events_obs])
    # S1 dismisses popup by tapping [1] "閉じる"
    s1 = _FakeS1([S1Prediction(done_prob=0.05, action="tap:1", action_confidence=0.95)])
    s2 = _FakeS2([])
    writer = TraceWriter(tmp_path / "healed")

    events = []
    res = Replayer(ReplayConfig(fallback="hybrid")).replay_steps(
        recorded,
        DeviceInfo(serial="ios-1", platform="ios"),
        rein,
        system1=s1,
        system2=s2,
        trace_writer=writer,
        run_id="heal01",
        on_event=events.append,
    )
    assert [e.index for e in events if e.kind == "trace"] == [0, 0, 1]
    assert [(e.kind, e.index) for e in events if e.kind.startswith("step_")] == [
        ("step_started", 0),
        ("step_recovered", 0),
        ("step_started", 1),
        ("step_passed", 1),
    ]
    assert events[0].kind == "run_started"
    assert events[-1].kind == "run_finished"

    assert res.succeeded is True
    assert res.recovery.actions == 1
    assert res.s1_steps == 1
    assert res.s0_steps == 2  # resumed S0 for tap イベント + done!
    assert s2.calls == 0
    saved = load_trace_steps(writer.trace_path)
    assert [s.decision.source for s in saved] == ["s1", "s0", "s0"]
    assert "replay_recovery" in (saved[0].decision.escalation_reason or "")


def test_auto_wait_recovers_delayed_element_and_assert() -> None:
    from autocruise.scenarios.models import Locator, Scenario, ScenarioStep
    from autocruise.verification.assertions import ScreenExpect

    loading_obs = Observation(
        step=1,
        current_app="com.example.app",
        elements=[Element(index=0, role="text", text="読み込み中...")],
        screenshot_bytes=b"LOAD",
    )
    ready_obs = Observation(
        step=1,
        current_app="com.example.app",
        elements=[
            Element(index=0, role="tap", text="ランキング", frame=Frame(x=10, y=100, width=80, height=30)),
        ],
        screenshot_bytes=b"READY",
    )
    after_obs = Observation(
        step=2,
        current_app="com.example.app",
        elements=[Element(index=0, role="text", text="ランキング一覧")],
        screenshot_bytes=b"AFTER",
    )
    sc = Scenario(
        name="delayed-ui",
        app="com.example.app",
        steps=[
            ScenarioStep(action="tap", intent="ランキングを開く", locator=Locator(text="ランキング")),
            ScenarioStep(
                action="assert", intent="一覧表示確認", expect=ScreenExpect(all_text=["ランキング一覧"])
            ),
        ],
    )
    # First observe is still loading, second observe shows the button, third shows loading, fourth shows result
    rein = _FakeRein([loading_obs, ready_obs, loading_obs, after_obs])
    res = Replayer(
        ReplayConfig(fallback="none", step_wait_sec=1.0, step_poll_interval_sec=0.01)
    ).replay_scenario(sc, DeviceInfo(serial="ios-1", platform="ios"), rein, activate_app=False)
    assert res.succeeded is True
    assert res.s0_steps == 2
    assert res.duration_sec >= 0.0


def test_match_recorded_element_without_role_and_nth_with_text() -> None:
    from autocruise.scenarios.models import Locator, ScenarioStep
    from autocruise.scenarios.resolver import resolve_scenario_step

    els = [
        Element(index=0, role="text", text="アプリ", frame=Frame(x=200, y=110, width=40, height=20)),
        Element(index=1, role="tap", text="配信を探す", frame=Frame(x=20, y=300, width=80, height=30)),
        Element(index=2, role="tap", text="配信を探す", frame=Frame(x=20, y=500, width=80, height=30)),
    ]
    # Role omitted -> still matches text
    matched = match_recorded_element(Element(index=0, role="", text="アプリ"), els)
    assert matched is not None and matched.index == 0

    # nth + text works without NameError and picks in top-to-bottom order
    obs = Observation(step=1, current_app="com.example.app", elements=els)
    act, err = resolve_scenario_step(
        ScenarioStep(action="tap", locator=Locator(role="tap", text="配信を探す", nth=1)),
        obs,
    )
    assert err is None and act is not None and act.target == 2


def test_device_locked_and_failure_diagnostics() -> None:
    from autocruise.reporting.junit import render_junit_xml
    from autocruise.scenarios.models import Locator, Scenario, ScenarioStep

    locked_obs = Observation(
        step=1,
        current_app="com.example.app",
        elements=[
            Element(index=0, role="tap", id="flashlight-orb-button", text="フラッシュライト"),
            Element(index=1, role="text", id="call-to-action-label", text="上にスワイプして ロック解除"),
        ],
    )
    sc = Scenario(
        name="lock-check",
        app="com.example.app",
        steps=[ScenarioStep(action="tap", intent="ホームを開く", locator=Locator(text="ホーム"))],
    )
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc, DeviceInfo(serial="ios-1", platform="ios"), _FakeRein([locked_obs]), activate_app=False
    )
    assert res.succeeded is False
    assert res.stop_reason == "device_locked"
    assert res.failed_step == 1
    assert res.failed_intent == "ホームを開く"
    assert "フラッシュライト" in res.actual_texts

    xml = render_junit_xml([res], suite_name="smoke")
    assert "failed_step=#1" in xml
    assert "device_locked" in xml


def test_visual_overlap_ignores_stacked_offscreen_recycled_cells() -> None:
    from autocruise.verification.layout import find_overlapping_elements

    # Simulate 4 recycled cells stacked at the exact same (0, 144) origin
    els = [
        Element(index=i, role="text", text=f"Game {i}", frame=Frame(x=0, y=144, width=280, height=14))
        for i in range(4)
    ]
    assert find_overlapping_elements(els, screen_width=393, screen_height=852) == []


def test_observe_rein_error_returns_clean_fail_result() -> None:
    from autocruise.devices.rein import ReinError
    from autocruise.scenarios.models import Locator, Scenario, ScenarioStep

    class _CrashingRein:
        def observe(self, device: DeviceInfo, step: int) -> Observation:
            raise ReinError("Lost connection to the application (pid 525).", status_code=500, code="internal")

        def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
            return None

    sc = Scenario(
        name="crash-resilience",
        app="com.example.app",
        steps=[ScenarioStep(action="tap", intent="タブを開く", locator=Locator(text="ホーム"))],
    )
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc, DeviceInfo(serial="ios-1", platform="ios"), _CrashingRein(), activate_app=False
    )
    assert res.succeeded is False
    assert res.status == "failed"
    assert res.stop_reason.startswith("app_crashed(")
    assert res.failed_step == 1
    assert res.failed_intent == "タブを開く"


def test_review_finds_returning_target_without_model_input():
    class ReviewingDriver(_FakeRein):
        def observe_for_review(self, device, step):
            return self.observe(device, step)

    target = Element(index=0, role="tap", id="continue", text="Continue")
    recorded = [_step(1, [target], Action(kind="tap", target=0))]
    empty = Observation(step=1, current_app="com.example.tasks")
    driver = ReviewingDriver([empty, empty.model_copy(update={"elements": [target]})])
    model = _FakeS1([])
    result = Replayer(ReplayConfig(fallback="s1")).replay_steps(
        recorded, DeviceInfo(serial="sim", platform="ios"), driver, system1=model
    )
    assert result.succeeded and model.calls == 0
    assert driver._obs_idx == 2 and result.recovery.actions == 0
    assert [a.target for a in driver.executed] == [0]


def test_changed_window_layer_invalidates_proposed_dismissal():
    from autocruise.devices.hierarchy import parse_hierarchy

    class ReviewingDriver(_FakeRein):
        def observe_for_review(self, device, step):
            return self.observe(device, step)

    def dialog(layer):
        frame = Frame(x=0, y=0, width=10, height=10)
        elements = [
            Element(index=0, role="dialog", frame=frame),
            Element(index=1, role="tap", text="Close", selector="#close", frame=frame),
        ]
        node = {"visible": True, "enabled": True, "frame": frame.model_dump()}
        raw = {
            "elements": [{"nodePath": []}, {"nodePath": [0]}],
            "hierarchy": {
                **node,
                "role": "dialog",
                "window": {"layer": layer},
                "children": [{**node, "role": "tap"}],
            },
        }
        return Observation(
            step=1,
            current_app="com.example.tasks",
            elements=elements,
            hierarchy=parse_hierarchy(raw, elements),
        )

    target = Element(index=0, role="tap", id="continue", text="Continue")
    recorded = [_step(1, [target], Action(kind="tap", target=0))]
    driver = ReviewingDriver([dialog(0), dialog(0), dialog(1), dialog(2)])
    model = _FakeS1([S1Prediction(done_prob=0.05, action="tap:1", action_confidence=0.95)])
    result = Replayer(ReplayConfig(fallback="s1")).replay_steps(
        recorded, DeviceInfo(serial="sim", platform="android"), driver, system1=model
    )
    assert not result.succeeded and model.calls == 2
    assert driver.executed == [] and result.recovery.actions == 0
