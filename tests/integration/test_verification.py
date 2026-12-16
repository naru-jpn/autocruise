"""Unit tests for Phase 1 verification features (L0 ID/wait_for/crash, L1 layout, L3 ai_assert)."""

from __future__ import annotations

from autocruise.ai.providers.vision import parse_visual_assert_json
from autocruise.core.models import Action, DeviceInfo, Element, Frame, Observation
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.models import Scenario, ScenarioStep
from autocruise.verification.assertions import ScreenExpect
from autocruise.verification.layout import (
    LayoutCheckConfig,
    find_offscreen_elements,
    find_overlapping_elements,
)


class _FakeRein:
    def __init__(self, observations: list[Observation]) -> None:
        self._obs = observations
        self._idx = 0

    def observe(self, device: DeviceInfo, step: int) -> Observation:
        item = self._obs[min(self._idx, len(self._obs) - 1)]
        self._idx += 1
        return item.model_copy(update={"step": step})

    def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
        return None


class _FakeVisualS2:
    def __init__(self, result: tuple[bool, str]) -> None:
        self._result = result
        self.calls: list[str] = []

    def decide(self, goal, obs, history, s1_hint=None):
        return Action(kind="done")

    def verify_visual(self, prompt: str, obs: Observation) -> tuple[bool, str]:
        self.calls.append(prompt)
        return self._result

    def triage_failure(
        self,
        goal: str,
        stop_reason: str,
        obs: Observation | None = None,
        history: list[str] | None = None,
    ) -> dict[str, str]:
        return {"category": "app_bug", "summary": stop_reason, "next_action": "inspect"}


def test_l0_id_and_min_elements_expectations() -> None:
    obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[
            Element(index=0, role="tap", id="noticeIcon", text=""),
            Element(index=1, role="tap", id="ic_search_home", text=""),
        ],
        screenshot_bytes=b"JPG",
    )
    ok, reason = ScreenExpect(
        app="com.example.tasks",
        all_id=["noticeIcon"],
        any_id=["ic_search_home", "other"],
        not_id=["error_dialog"],
        min_elements=2,
    ).check(obs)
    assert ok is True and reason is None

    ok2, reason2 = ScreenExpect(all_id=["missing_btn"]).check(obs)
    assert ok2 is False and reason2 is not None and "missing_required_id" in reason2

    ok3, reason3 = ScreenExpect(min_elements=5).check(obs)
    assert ok3 is False and reason3 is not None and "too_few_elements" in reason3


def test_l0_wait_for_polls_until_ready_and_times_out() -> None:
    loading = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="読み込み中...")],
        screenshot_bytes=b"IMG1",
    )
    loaded = Observation(
        step=2,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="tap", id="ic_search_home", text="ホーム")],
        screenshot_bytes=b"IMG2",
    )
    sc = Scenario(
        name="wait_test",
        app="com.example.tasks",
        steps=[
            ScenarioStep(
                action="wait_for",
                intent="ホーム読み込み完了を待つ",
                timeout_sec=1.0,
                poll_interval_sec=0.0,
                expect=ScreenExpect(all_id=["ic_search_home"]),
            )
        ],
    )
    res_ok = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([loading, loaded]),
        activate_app=False,
    )
    assert res_ok.succeeded is True
    assert res_ok.s0_steps == 1

    # Timeout case
    sc_short = sc.model_copy(
        update={"steps": [sc.steps[0].model_copy(update={"timeout_sec": 0.0, "poll_interval_sec": 0.0})]}
    )
    res_timeout = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc_short,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([loading]),
        activate_app=False,
    )
    assert res_timeout.succeeded is False
    assert "wait_for_timeout" in res_timeout.stop_reason


def test_l0_app_crash_detection_fails_fast_on_springboard() -> None:
    crashed_obs = Observation(
        step=1,
        current_app="com.apple.springboard",
        elements=[Element(index=0, role="tap", text="Tasks")],
        screenshot_bytes=b"HOME",
    )
    sc = Scenario(
        name="crash_test",
        app="com.example.tasks",
        steps=[ScenarioStep(action="assert", expect=ScreenExpect(any_text=["ホーム"]))],
    )
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([crashed_obs]),
        activate_app=False,
    )
    assert res.succeeded is False
    assert res.stop_reason.startswith("app_crashed(")


def test_l1_layout_overlap_and_offscreen_detection() -> None:
    overlapping = [
        Element(index=0, role="text", text="タイトルA", frame=Frame(x=20, y=100, width=120, height=30)),
        Element(index=1, role="text", text="タイトルB", frame=Frame(x=30, y=105, width=120, height=30)),
    ]
    issues = find_overlapping_elements(overlapping, max_overlap_ratio=0.45)
    assert len(issues) == 1 and "layout_overlap" in issues[0]

    # Parent container containing child text should NOT trigger overlap
    nested = [
        Element(index=0, role="tap", text="ボタン全体", frame=Frame(x=10, y=100, width=200, height=50)),
        Element(index=1, role="text", text="ラベル", frame=Frame(x=30, y=110, width=80, height=25)),
    ]
    assert find_overlapping_elements(nested) == []

    clipped = [
        Element(index=0, role="tap", text="右端ボタン", frame=Frame(x=360, y=100, width=80, height=40)),
    ]
    clip_issues = find_offscreen_elements(clipped, screen_width=393.0)
    assert len(clip_issues) == 1 and "offscreen_clip" in clip_issues[0]

    # Integrated in ScreenExpect.check
    obs_bad = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=overlapping,
        screenshot_bytes=b"JPG",
    )
    ok, reason = ScreenExpect(
        layout_check=LayoutCheckConfig(detect_blank_screen=False, detect_overlap=True)
    ).check(obs_bad)
    assert ok is False and reason is not None and "layout_overlap" in reason


def test_l3_ai_assert_off_skips_and_on_verifies() -> None:
    obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="ホーム")],
        screenshot_bytes=b"JPG",
    )
    sc = Scenario(
        name="visual_check",
        app="com.example.tasks",
        steps=[
            ScenarioStep(
                action="ai_assert",
                intent="ホーム視覚チェック",
                prompt="サムネイル画像が正常に表示されていること",
            )
        ],
    )

    # Mode OFF: zero VLM calls, passes immediately
    s2 = _FakeVisualS2((False, "should not be called"))
    res_off = Replayer(ReplayConfig(fallback="none", ai_assert="off")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs]),
        activate_app=False,
        system2=s2,
    )
    assert res_off.succeeded is True
    assert s2.calls == []

    # Mode ON (pass)
    s2_ok = _FakeVisualS2((True, "Thumbnails loaded cleanly"))
    res_on_ok = Replayer(ReplayConfig(fallback="none", ai_assert="on")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs]),
        activate_app=False,
        system2=s2_ok,
    )
    assert res_on_ok.succeeded is True
    assert res_on_ok.s2_steps == 1
    assert len(s2_ok.calls) == 1

    # Mode ON (fail)
    s2_fail = _FakeVisualS2((False, "Loading spinner stuck in center"))
    res_on_fail = Replayer(ReplayConfig(fallback="none", ai_assert="on")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs]),
        activate_app=False,
        system2=s2_fail,
    )
    assert res_on_fail.succeeded is False
    assert "ai_assert_failed:Loading spinner stuck" in res_on_fail.stop_reason

    assert parse_visual_assert_json('```json\n{"passed": true, "reason": "ok"}\n```') == (True, "ok")


def test_phase2_subflow_include_expansion_and_cycle_guard(tmp_path) -> None:
    import pytest

    from autocruise.scenarios.loader import load_scenario, save_scenario
    from autocruise.scenarios.models import Locator

    flows_dir = tmp_path / "flows"
    flows_dir.mkdir()
    sub = Scenario(
        name="go_home",
        steps=[ScenarioStep(action="tap", intent="go ${tab}", locator=Locator(text="${tab}"))],
    )
    save_scenario(sub, flows_dir / "go_home.yaml")
    flow = flows_dir / "go_home.yaml"
    flow.write_text("inputs: {tab: {required: true}}\n" + flow.read_text())

    main_sc = Scenario(
        name="main_flow",
        vars={"tab": "ホーム"},
        steps=[
            ScenarioStep(action="include", include="go_home", arguments={"tab": "${tab}"}),
            ScenarioStep(action="assert", expect=ScreenExpect(any_text=["ホーム"])),
        ],
    )
    save_scenario(main_sc, tmp_path / "main.yaml")
    loaded = load_scenario(tmp_path / "main.yaml")
    assert len(loaded.steps) == 2
    assert loaded.steps[0].action == "tap"
    assert loaded.steps[0].locator is not None and loaded.steps[0].locator.text == "ホーム"

    # Circular include raises ValueError
    cyc = Scenario(name="cyc", steps=[ScenarioStep(action="include", include="cyc")])
    save_scenario(cyc, tmp_path / "cyc.yaml")
    save_scenario(cyc, flows_dir / "cyc.yaml")
    with pytest.raises(ValueError, match="Circular"):
        load_scenario(tmp_path / "cyc.yaml")


def test_phase2_nth_locator_and_setup_hooks() -> None:
    from autocruise.scenarios.models import Locator, ScenarioSetup

    class _SetupRein(_FakeRein):
        def __init__(self, obs_list):
            super().__init__(obs_list)
            self.events: list[str] = []

        def relaunch_app(self, serial: str, app: str) -> None:
            self.events.append(f"relaunch:{app}")

        def open_url(self, serial: str, url: str) -> None:
            self.events.append(f"open_url:{url}")

        def act(self, device, action, elements):
            self.events.append(f"tap:{action.target}")

    obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[
            Element(index=5, role="tap", text="配信B", frame=Frame(x=10, y=300, width=100, height=50)),
            Element(index=2, role="tap", text="配信A", frame=Frame(x=10, y=150, width=100, height=50)),
        ],
        screenshot_bytes=b"JPG",
    )
    sc = Scenario(
        name="nth_test",
        app="com.example.tasks",
        setup=ScenarioSetup(relaunch=True, open_url="tasks://home"),
        steps=[
            ScenarioStep(
                action="tap",
                intent="2番目の配信を開く",
                locator=Locator(role="tap", nth=1),
            )
        ],
    )
    rein = _SetupRein([obs])
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        rein,
    )
    assert res.succeeded is True
    assert rein.events == ["relaunch:com.example.tasks", "open_url:tasks://home", "tap:5"]


def test_phase2_diff_gated_ai_assert_skips_unchanged_baseline(tmp_path) -> None:
    obs_same = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="12:34"), Element(index=1, role="tap", text="ホーム")],
        screenshot_bytes=b"JPG",
    )
    obs_same_new_clock = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="12:59"), Element(index=1, role="tap", text="ホーム")],
        screenshot_bytes=b"JPG2",
    )
    obs_changed = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="text", text="エラー発生")],
        screenshot_bytes=b"JPG3",
    )
    sc = Scenario(
        name="diff_visual",
        app="com.example.tasks",
        steps=[ScenarioStep(action="ai_assert", prompt="崩れがないこと")],
    )
    cfg = ReplayConfig(fallback="none", ai_assert="diff", baseline_dir=tmp_path / "baselines")
    s2 = _FakeVisualS2((True, "Looks good"))

    # 1st run: no baseline yet -> calls VLM once and saves baseline
    r1 = Replayer(cfg).replay_scenario(
        sc, DeviceInfo(serial="ios-1", platform="ios"), _FakeRein([obs_same]), activate_app=False, system2=s2
    )
    assert r1.succeeded is True and len(s2.calls) == 1

    # 2nd run: only clock digits changed -> fingerprint unchanged -> SKIPS VLM!
    r2 = Replayer(cfg).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs_same_new_clock]),
        activate_app=False,
        system2=s2,
    )
    assert r2.succeeded is True and len(s2.calls) == 1 and r2.s0_steps == 1

    # 3rd run: UI actually changed -> calls VLM again!
    r3 = Replayer(cfg).replay_scenario(
        sc,
        DeviceInfo(serial="ios-1", platform="ios"),
        _FakeRein([obs_changed]),
        activate_app=False,
        system2=s2,
    )
    assert r3.succeeded is True and len(s2.calls) == 2


def test_phase3_junit_xml_flakiness_triage_and_profiles(tmp_path) -> None:
    from autocruise.ai.providers.vision import parse_triage_json
    from autocruise.core.models import RunResult, StepDecision, TraceStep
    from autocruise.evidence.store import compute_flakiness_stats
    from autocruise.evidence.trace import TraceWriter
    from autocruise.project.config import load_config
    from autocruise.reporting.junit import render_junit_xml, write_junit_xml

    # JUnit XML
    results = [
        RunResult(
            run_id="r1",
            goal="smoke_a",
            mode="replay",
            succeeded=True,
            status="pass",
            stop_reason="completed",
            steps=3,
            s0_steps=3,
        ),
        RunResult(
            run_id="r2",
            goal="smoke_b",
            mode="replay",
            succeeded=False,
            status="fail",
            stop_reason="app_crashed(expected=a, actual=springboard)",
            steps=1,
            s0_steps=1,
        ),
    ]
    xml_path = write_junit_xml(results, tmp_path / "junit.xml")
    xml_text = xml_path.read_text(encoding="utf-8")
    assert 'tests="2"' in xml_text and 'failures="1"' in xml_text
    assert "app_crashed" in xml_text and "smoke_a" in render_junit_xml(results)

    # Flakiness stats (1 pass + 1 fail for same goal -> flaky=True)
    runs_dir = tmp_path / "runs"
    for rid, ok, st in [("r_ok", True, "pass"), ("r_fail", False, "fail")]:
        w = TraceWriter(runs_dir / rid)
        w.write_step(
            TraceStep(
                run_id=rid,
                step=1,
                goal="login_flow",
                platform="ios",
                image="frames/0001.jpg",
                elements=[],
                context="Goal: login_flow",
                decision=StepDecision(source="s0", action=Action(kind="done")),
            ),
            b"JPG",
        )
        w.write_meta(
            RunResult(
                run_id=rid,
                goal="login_flow",
                mode="replay",
                succeeded=ok,
                status=st,
                stop_reason="done" if ok else "timeout",
                steps=1,
                s0_steps=1,
            )
        )
    stats = compute_flakiness_stats(runs_dir)
    assert len(stats) == 1
    assert stats[0]["goal"] == "login_flow"
    assert stats[0]["flaky"] is True
    assert stats[0]["success_rate"] == 0.5

    # Failure triage JSON parser
    tri = parse_triage_json(
        '{"category": "app_bug", "summary": "Crash on tap", "next_action": "Check crash log"}'
    )
    assert tri["category"] == "app_bug"

    # Environment profiles in autocruise.toml
    toml_path = tmp_path / "autocruise.toml"
    toml_path.write_text(
        """
app = "com.example.tasks.staging"
deny_words = ["配信開始"]

[profiles.production]
app = "com.example.tasks"
read_only = true
ai_assert = "diff"
extra_deny_words = ["購入", "課金"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    prod = load_config(toml_path, profile="production")
    assert prod.app == "com.example.tasks"
    assert prod.read_only is True
    assert prod.ai_assert == "diff"
    assert set(prod.deny_words) >= {"配信開始", "購入", "課金"}


def test_read_only_guard_and_visual_oracle_protocol_parity() -> None:
    import httpx
    import pytest

    from autocruise.ai.protocols import VisualOracle
    from autocruise.ai.providers.vision import AnthropicSystem2, OpenAICompatibleSystem2
    from autocruise.scenarios.models import Locator

    assert isinstance(OpenAICompatibleSystem2(api_key="test", model="test"), VisualOracle)
    anth = AnthropicSystem2(
        model="test",
        api_key="test",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "text",
                            "text": '{"category": "stale_test", "summary": "Button renamed", "next_action": "Update locator"}',
                        }
                    ]
                },
            )
        ),
    )
    assert isinstance(anth, VisualOracle)
    tri = anth.triage_failure("login", "element_not_found")
    assert tri["category"] == "stale_test"
    anth.close()

    # read_only blocks `type` and deny-listed `tap`
    obs = Observation(
        step=1,
        current_app="com.example.tasks",
        elements=[Element(index=0, role="tap", text="配信開始する")],
        screenshot_bytes=b"JPG",
    )
    sc_deny = Scenario(
        name="ro_deny",
        steps=[ScenarioStep(action="tap", locator=Locator(role="tap", text="配信開始する"))],
    )
    res_deny = Replayer(
        ReplayConfig(fallback="none", read_only=True, deny_words=["配信開始"])
    ).replay_scenario(
        sc_deny, DeviceInfo(serial="ios-1", platform="ios"), _FakeRein([obs]), activate_app=False
    )
    assert res_deny.succeeded is False
    assert "read_only_blocked:deny_word" in res_deny.stop_reason

    sc_type = Scenario(name="ro_type", steps=[ScenarioStep(action="type", text="hello")])
    res_type = Replayer(ReplayConfig(fallback="none", read_only=True)).replay_scenario(
        sc_type, DeviceInfo(serial="ios-1", platform="ios"), _FakeRein([obs]), activate_app=False
    )
    assert res_type.succeeded is False
    assert res_type.stop_reason == "read_only_blocked:type"

    # ScenarioStep validator rejects empty include
    with pytest.raises(ValueError, match="include"):
        ScenarioStep(action="include", include="")
