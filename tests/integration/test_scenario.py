"""Unit tests for `autocruise.scenarios`, `autocruise compile`, and `Replayer.replay_scenario`."""

from __future__ import annotations

from pathlib import Path

from autocruise.cli.main import main as cli_main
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
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.compiler import compile_trace_steps
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.models import Locator, Scenario, ScenarioStep
from autocruise.verification.assertions import ScreenExpect


class _FakeRein:
    def __init__(self, observations: list[Observation]) -> None:
        self._obs = observations
        self._i = 0
        self.activated: list[str] = []
        self.executed: list[Action] = []

    def activate_app(self, serial: str, app_id: str) -> None:
        self.activated.append(app_id)

    def observe(self, device: DeviceInfo, step: int) -> Observation:
        idx = min(self._i, len(self._obs) - 1)
        self._i += 1
        return self._obs[idx].model_copy(update={"step": step})

    def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
        self.executed.append(action)


class _FakeS1:
    def __init__(self, preds: list[S1Prediction]) -> None:
        self._preds = preds
        self._i = 0

    def predict(self, goal: str, obs: Observation, history=None) -> S1Prediction:
        p = self._preds[min(self._i, len(self._preds) - 1)]
        self._i += 1
        return p


def test_compile_yaml_roundtrip_filters_dynamic_text(tmp_path: Path) -> None:
    steps = [
        TraceStep(
            run_id="r1",
            step=1,
            goal="お知らせを開く",
            platform="ios",
            current_app="com.example.tasks",
            image="frames/0001.jpg",
            elements=[
                Element(index=0, role="text", text="09:15", frame=Frame(x=40, y=19, width=40, height=20)),
                Element(
                    index=1,
                    role="tap",
                    id="noticeIcon",
                    text="",
                    frame=Frame(x=16, y=68, width=30, height=30),
                ),
            ],
            context="Goal: お知らせを開く",
            decision=StepDecision(source="s1", action=Action(kind="tap", target=1)),
        ),
        TraceStep(
            run_id="r1",
            step=2,
            goal="お知らせを開く",
            platform="ios",
            current_app="com.example.tasks",
            image="frames/0002.jpg",
            elements=[
                Element(index=0, role="text", text="09:15", frame=Frame(x=40, y=19, width=40, height=20)),
                Element(index=1, role="tap", text="消音モード", frame=Frame(x=84, y=21, width=20, height=20)),
                Element(index=2, role="text", text="お知らせ", frame=Frame(x=20, y=70, width=80, height=24)),
                Element(
                    index=3,
                    role="text",
                    text="これはとても長い日替わりの運営ニュース本文です。毎日変わります。",
                    frame=Frame(x=20, y=200, width=300, height=80),
                ),
                Element(
                    index=4, role="tap", text="プレゼント", frame=Frame(x=20, y=120, width=80, height=30)
                ),
            ],
            context="Goal: お知らせを開く",
            decision=StepDecision(source="s1", action=Action(kind="done")),
        ),
    ]

    sc = compile_trace_steps(steps, name="open-notice")
    assert sc.app == "com.example.tasks"
    assert len(sc.steps) == 2
    assert sc.steps[0].action == "tap"
    assert sc.steps[0].locator is not None and sc.steps[0].locator.id == "noticeIcon"
    assert sc.steps[1].action == "assert"
    assert sc.steps[1].expect is not None
    # Dynamic clock, status bar noise, and long news body must be excluded from anchors!
    assert "お知らせ" in sc.steps[1].expect.any_text
    assert "プレゼント" in sc.steps[1].expect.any_text
    assert "09:15" not in sc.steps[1].expect.any_text
    assert "消音モード" not in sc.steps[1].expect.any_text

    out_yaml = tmp_path / "open_notice.yaml"
    save_scenario(sc, out_yaml)
    loaded = load_scenario(out_yaml)
    assert loaded.steps[0].locator.id == "noticeIcon"
    assert loaded.steps[1].condition.all[1].any
    assert "frame:" not in out_yaml.read_text()


def test_scenario_vars_and_pass_replay() -> None:
    sc = Scenario(
        name="search-query",
        app="com.example.app",
        vars={"query": "default"},
        steps=[
            ScenarioStep(
                action="type",
                intent="Search for ${query}",
                locator=Locator(role="input", text="Search"),
                text="${query}",
            ),
            ScenarioStep(
                action="assert",
                intent="Results for ${query}",
                expect=ScreenExpect(app="com.example.app", all_text=["${query}"]),
            ),
        ],
    )
    rein = _FakeRein(
        [
            Observation(
                step=1,
                current_app="com.example.app",
                elements=[Element(index=0, role="input", text="Search")],
                screenshot_bytes=b"IMG1",
            ),
            Observation(
                step=2,
                current_app="com.example.app",
                elements=[Element(index=0, role="text", text="Results: tasks")],
                screenshot_bytes=b"IMG2",
            ),
        ]
    )
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        rein,
        vars_override={"query": "tasks"},
    )
    assert res.succeeded is True
    assert res.status == "passed"
    assert res.s0_steps == 2
    assert rein.activated == ["com.example.app"]
    assert rein.executed[0].text == "tasks"


def test_false_positive_done_blocked_by_explicit_expect() -> None:
    """If S1 prematurely returns `done` during healing without satisfying `expect`, replay must fail."""
    sc = Scenario(
        name="open-detail-settings",
        app="com.example.tasks",
        steps=[
            ScenarioStep(
                action="assert",
                intent="配信の詳細設定画面を開く",
                expect=ScreenExpect(app="com.example.tasks", all_text=["詳細設定"]),
            )
        ],
    )
    wrong_screen = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="ホーム")],
        screenshot_bytes=b"IMG",
    )
    rein = _FakeRein([wrong_screen])
    # S1 mistakenly claims done_prob=0.95 even though "詳細設定" is NOT on screen!
    s1 = _FakeS1([S1Prediction(done_prob=0.95, action="escalate", action_confidence=0.9)])

    res = Replayer(ReplayConfig(fallback="s1")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        rein,
        activate_app=False,
        system1=s1,
    )
    assert res.succeeded is False
    assert res.status == "failed"
    assert res.failure.code == "expect_failed"
    assert res.recovery.model_calls == 0


def test_cli_compile_command(tmp_path: Path) -> None:
    run_dir = tmp_path / "run01"
    w = TraceWriter(run_dir)
    w.write_step(
        TraceStep(
            run_id="run01",
            step=1,
            goal="Back",
            platform="ios",
            current_app="com.example.tasks",
            image="frames/0001.jpg",
            elements=[Element(index=0, role="text", text="詳細設定")],
            context="Goal: Back",
            decision=StepDecision(source="s1", action=Action(kind="back")),
        ),
        b"IMG",
    )
    out_yaml = tmp_path / "compiled.yaml"
    rc = cli_main(["compile", str(run_dir), "-o", str(out_yaml), "--name", "demo"])
    assert rc == 0
    sc = load_scenario(out_yaml)
    assert sc.name == "demo"
    assert len(sc.steps) == 1
    assert sc.steps[0].action == "back"


def test_pick_static_anchors_prefers_visible_text_over_resource_names() -> None:
    from autocruise.scenarios.compiler import _pick_static_anchors
    from autocruise.scenarios.models import is_resource_label

    assert is_resource_label("ic_event_emomo") is True
    assert is_resource_label("btn_close") is True
    assert is_resource_label("イベント") is False
    assert is_resource_label("Settings") is False

    elements = [
        Element(index=0, role="tap", text="ic_event_emomo", frame=Frame(x=10, y=100, width=30, height=30)),
        Element(index=1, role="tap", text="ic_event_ranking", frame=Frame(x=50, y=100, width=30, height=30)),
        Element(index=2, role="text", text="イベント", frame=Frame(x=10, y=60, width=80, height=30)),
        Element(index=3, role="text", text="エモモ", frame=Frame(x=10, y=300, width=80, height=30)),
        Element(index=4, role="text", text="ランキング", frame=Frame(x=10, y=350, width=80, height=30)),
        Element(index=5, role="text", text="キャンペーン", frame=Frame(x=10, y=400, width=80, height=30)),
    ]
    anchors = _pick_static_anchors(elements, max_anchors=4)
    assert anchors == ["イベント", "エモモ", "ランキング", "キャンペーン"]
    assert all(not is_resource_label(a) for a in anchors)


def test_compile_promotes_tap_xy_to_locator_preferring_id() -> None:
    elements = [
        Element(
            index=0,
            role="tap",
            text="コンテナ",
            frame=Frame(x=0, y=50, width=400, height=60),
        ),
        Element(
            index=1,
            role="tap",
            id="ic_search_home",
            text="",
            selector='id="ic_search_home"',
            frame=Frame(x=330, y=70, width=30, height=30),
        ),
    ]
    step = TraceStep(
        run_id="r1",
        step=1,
        goal="検索を開く",
        platform="ios",
        current_app="com.example.tasks",
        image="frames/0001.jpg",
        elements=elements,
        context="Goal: 検索を開く",
        decision=StepDecision(source="s2", action=Action(kind="tap_xy", x=345.0, y=85.0)),
    )
    sc = compile_trace_steps([step], name="promote_test")
    assert len(sc.steps) == 1
    assert sc.steps[0].action == "tap"
    assert sc.steps[0].locator is not None
    assert sc.steps[0].locator.id == "ic_search_home"


def test_lint_scenario_and_cli_strict_exit_code(tmp_path: Path) -> None:
    from autocruise.scenarios.lint import lint_scenario

    sc = Scenario(
        name="mixed_health",
        app="com.example.tasks",
        steps=[
            ScenarioStep(action="tap", locator=Locator(id="noticeIcon", text="")),
            ScenarioStep(action="tap", locator=Locator(text="ホーム")),
            ScenarioStep(action="tap_xy", x=100, y=200, tap_xy_reason="canvas"),
            ScenarioStep(action="tap_xy", x=248, y=75, intent="ミッションを開く"),
        ],
    )
    report = lint_scenario(sc)
    assert report.strong == 1
    assert report.medium == 2
    assert report.weak == 1
    assert report.steps[3].code == "tap_xy_fragile"

    sc_path = tmp_path / "mixed.yaml"
    save_scenario(sc, sc_path)
    assert cli_main(["lint", str(sc_path)]) == 0
    assert cli_main(["lint", "--strict", str(sc_path)]) == 1


def test_strict_locators_blocks_fragile_tap_xy_but_allows_canvas() -> None:
    obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="ホーム")],
        screenshot_bytes=b"IMG",
    )
    sc_fragile = Scenario(
        name="strict_fragile",
        strict_locators=True,
        steps=[ScenarioStep(action="tap_xy", x=248, y=75, tap_xy_reason="missing_id")],
    )
    res_fail = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc_fragile,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs]),
        activate_app=False,
    )
    assert res_fail.succeeded is False
    assert "strict_locators_blocked_tap_xy" in res_fail.stop_reason

    sc_canvas = Scenario(
        name="strict_canvas",
        strict_locators=True,
        steps=[ScenarioStep(action="tap_xy", x=200, y=400, tap_xy_reason="canvas")],
    )
    res_ok = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc_canvas,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs]),
        activate_app=False,
    )
    assert res_ok.succeeded is True
