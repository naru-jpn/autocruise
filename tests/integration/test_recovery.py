"""Exercise recovery with scripted device states and no network or sleeps."""

import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest

from autocruise.ai.providers.vision import parse_visual_assert_json
from autocruise.cli import main
from autocruise.core.models import Action, DeviceInfo, Element, Observation, S1Prediction
from autocruise.devices.rein import ReinError
from autocruise.execution import budget, runner
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.loader import load_scenario


def screen(*ids, disabled=False, app="app"):
    return Observation(
        step=1,
        current_app=app,
        elements=[
            Element(index=i, id=key, text=key, role="button", disabled=disabled) for i, key in enumerate(ids)
        ],
    )


def prediction(choice="scroll_down", done=0):
    return S1Prediction(done_prob=done, action=choice, action_confidence=0.99)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    device = Mock()
    device.resolve_device.return_value = DeviceInfo(serial="sim", platform="ios")
    local, remote = Mock(), Mock(decide=Mock(), verify_visual=Mock(), triage_failure=Mock())
    local.predict.return_value = prediction()
    monkeypatch.setattr(runner, "ReinClient", lambda **kw: nullcontext(device))
    monkeypatch.setattr(runner, "WeighClient", lambda **kw: local)
    monkeypatch.setattr(runner, "create_system2", lambda *args, **kw: remote)
    Path("test.yaml").write_text("name: example\nsteps:\n  - tap: {id: open}\n")
    return device, local, remote


def run(env, *states, steps=None, mode="s1", **options):
    device, local, remote = env
    if steps:
        Path("test.yaml").write_text("name: example\nsteps:\n" + steps)
    device.observe.side_effect = states
    return Replayer(ReplayConfig(fallback=mode, **options)).replay_scenario(
        load_scenario(Path("test.yaml")), device.resolve_device(), device, system1=local, system2=remote
    )


@pytest.mark.parametrize("decision", ["back", "type", "tap_xy", "done", "tap", "escalate"])
def test_remote_cannot_skip_or_act_arbitrarily(env, decision):
    device, local, remote = env
    local.predict.return_value = prediction("escalate")
    remote.decide.return_value = Action(kind=decision, target=0 if decision == "tap" else None)
    result = run(env, screen("next"), mode="hybrid", steps="- tap: {id: open}\n- tap: {id: next}")
    assert result.status == "failed" and result.failure.code == "recovery_blocked"
    assert result.failure.step == 1 and result.failure.locator == {"id": "open"}
    assert result.failure.source_file == "test.yaml"
    assert result.metrics.remote_calls == result.metrics.weigh_calls == 1
    assert result.recovery.actions == 0 and result.recovery.model_calls == 2
    if decision == "tap":
        assert result.recovery.suggested_locator == {"id": "next"}
    device.act.assert_not_called()


def test_done_is_never_a_verdict(env):
    env[1].predict.return_value = prediction(done=1)
    result = run(env, screen())
    assert not result.succeeded and result.recovery.actions == 0
    env[0].act.assert_not_called()


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (screen("open", "open"), "target_ambiguous"),
        (screen("open", disabled=True), "target_disabled"),
        (screen("call-to-action-label"), "device_locked"),
        (ReinError("not running"), "app_crashed"),
        (ReinError("disconnected", code="not_found"), "observe_error"),
    ],
)
def test_no_intervention(env, state, reason):
    result = run(env, state)
    assert result.failure.code == reason and not result.failure.recoverable
    env[1].predict.assert_not_called()
    env[0].act.assert_not_called()


def test_no_recovery_in_read_only(env):
    assert not run(env, screen(), read_only=True).succeeded
    env[1].predict.assert_not_called()


def test_unknown_close_button_has_no_proof(env):
    env[1].predict.return_value = prediction("tap:0")
    assert run(env, screen("Close")).failure.code == "recovery_blocked"
    env[0].act.assert_not_called()


def test_inference_alone_is_not_recovery(env):
    result = run(env, screen(), screen("open"))
    assert result.status == "passed" and result.recovery.actions == 0
    assert result.recovery.model_calls == 1
    assert env[0].act.call_args.args[1].kind == "tap"


def test_cannot_advance_when_only_next_target_appears(env):
    result = run(
        env,
        screen(),
        screen(),
        screen("next"),
        limits={"max_steps": 1},
        steps="- tap: {id: open}\n- tap: {id: next}",
    )
    assert result.failure.code == "recovery_step_limit" and result.failed_step == 1
    assert env[0].act.call_count == 1


def test_scenario_budget_shared_across_steps(env):
    result = run(
        env,
        screen(),
        screen(),
        screen("open"),
        screen(),
        limits={"scenario_max_steps": 1},
        steps="- tap: {id: open}\n- tap: {id: next}",
    )
    assert result.failure.code == "recovery_step_limit" and result.failed_step == 2
    assert result.recovery.actions == 1


def test_reobserve_prevents_stale_action(env):
    result = run(env, screen("one"), screen("two"), screen("three"))
    assert result.failure.code == "recovery_attempt_limit"
    assert result.recovery.attempts == 2
    env[0].act.assert_not_called()


@pytest.mark.parametrize("field", ["timeout", "scenario_timeout"])
def test_late_model_response_is_discarded(env, monkeypatch, field):
    clock = Mock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr(budget, "time", clock)

    def slow(*args, timeout, choices):
        assert timeout == pytest.approx(0.1)
        clock.monotonic.return_value = 0.2
        return prediction()

    env[1].predict.side_effect = slow
    result = run(env, screen(), limits={field: "100ms"})
    assert result.failure.code == "recovery_timeout"
    assert result.recovery.duration_ms == 200
    env[0].act.assert_not_called()


@pytest.mark.parametrize(
    ("states", "reason"),
    [
        ([screen()], "recovery_stuck"),
        ([screen("changed"), screen("changed")], "repeated_action"),
        ([screen("open", app="another")], "unexpected_app"),
        ([screen("open", disabled=True)], "target_disabled"),
        ([screen("open", "open")], "target_ambiguous"),
    ],
)
def test_unsafe_followup_stops(env, states, reason):
    result = run(env, screen(), screen(), *states)
    assert result.failure.code == reason
    assert env[0].act.call_count == 1


def test_missed_expectation_cannot_be_retried_or_recovered(env, capsys):
    device, local, _ = env
    device.observe.return_value = screen("other")
    Path("test.yaml").write_text("name: case\nsteps: [{expect: {visible: {id: open}, timeout: 0s}}]")
    assert main(["run", "test.yaml", "--json", "--retries", "2", "--recovery", "local"]) == 1
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["attempts"] == 1 and result["verification"]["failed"] == 1
    assert result["failure"]["category"] == "verification"
    local.predict.assert_not_called()


def test_gate_keeps_actual_recovered_outcome(env, capsys):
    device, local, remote = env
    local.predict.return_value = prediction("escalate")
    remote.decide.return_value = Action(kind="scroll_down")
    device.observe.side_effect = [screen(), screen(), screen("open")]
    Path("autocruise.toml").write_text("""
[defaults]
timeout="0s"
[ai]
recovery=["fast","chat"]
[ai.providers.fast]
type="weigh"
model="weigh-2b-base"
[ai.providers.chat]
type="openai-compatible"
base_url="http://localhost:8001/v1"
model="demo"
[recovery]
allow=["scroll"]
timeout="2s"
[quality]
fail_on_recovery=true
[profiles.release.quality]
fail_on_retry=true
""")
    assert (
        main(
            [
                "run",
                "test.yaml",
                "--profile",
                "release",
                "--json",
                "--junit",
                "results.xml",
                "--trace-dir",
                "runs",
            ]
        )
        == 1
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["succeeded"] and not summary["accepted"]
    result = summary["results"][0]
    assert result["status"] == "recovered" and result["quality"]["violations"] == ["recovery"]
    assert 0 < remote.decide.call_args.kwargs["timeout"] <= 2
    assert [c.args[1].kind for c in device.act.call_args_list] == ["scroll_down", "tap"]
    assert json.loads(Path(result["trace_path"]).with_name("meta.json").read_text()) == result
    xml = ElementTree.parse("results.xml")
    assert xml.find(".//failure").get("type") == "QualityGate"
    assert xml.find(".//property[@name='status']").get("value") == "recovered"
    m = result["metrics"]
    assert m["observations"] == 3 and m["actions"] == 2
    assert sum(v for k, v in m.items() if k.endswith("_ms") and k != "total_ms") <= m["total_ms"]


def test_failed_action_never_retried(env, capsys):
    device, local, _ = env
    device.observe.return_value = screen("open")
    device.act.side_effect = ReinError("timeout", code="transport_error")
    assert main(["run", "test.yaml", "--retries", "3", "--recovery", "local", "--json"]) == 1
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["failure"]["code"] == "action_outcome_unknown"
    assert result["attempts"] == device.act.call_count == 1
    local.predict.assert_not_called()


def test_transient_before_action_preserves_history(env, capsys):
    device, _, _ = env
    device.observe.side_effect = [ReinError("transport", code="transport_error"), screen("open")]
    assert (
        main(["run", "test.yaml", "--retries", "1", "--fail-on-retry", "--trace-dir", "runs", "--json"]) == 1
    )
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["attempts"] == 2 and result["status"] == "passed"
    assert result["metrics"]["observations"] == 2 and result["metrics"]["retries"] == 1
    assert result["quality"]["violations"] == ["retry"]
    previous = result["previous_attempts"][0]
    assert previous["failure"]["code"] == "transport_error"
    assert previous["run_id"] != result["run_id"]
    assert len(list(Path("runs").glob("*/meta.json"))) == 2


def test_skipped_and_unreviewed_checks(env, capsys):
    env[0].observe.return_value = screen("open")
    Path("test.yaml").write_text("""name: check
steps:
  - vision: {prompt: Is it readable?}
  - expect: {visible: {id: open}, review: true}
""")
    assert (
        main(["run", "test.yaml", "--fail-on-skipped-checks", "--fail-on-unreviewed-checks", "--json"]) == 1
    )
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["status"] == "passed"
    assert result["quality"]["violations"] == ["skipped_checks", "unreviewed_checks"]
    assert result["verification"] == {"passed": 1, "skipped": 1, "failed": 0}


@pytest.mark.parametrize("passed", [True, False])
def test_vision_is_verification(env, passed):
    env[2].verify_visual.return_value = passed, "verdict"
    result = run(env, screen(), steps="- vision: {prompt: Is it readable?}", ai_assert="on")
    assert result.status == ("passed" if passed else "failed")
    assert result.metrics.remote_calls == 1 and result.recovery.model_calls == 0
    assert result.verification.failed == int(not passed)
    env[1].predict.assert_not_called()


def test_string_is_not_visual_success():
    with pytest.raises(ValueError):
        parse_visual_assert_json('{"passed":"false"}')


def test_recovery_does_not_become_part_of_recorded_test(env, capsys):
    device, _, _ = env
    device.observe.side_effect = [screen(), screen(), screen("open")]
    assert (
        main(
            [
                "run",
                "test.yaml",
                "--step-wait",
                "0",
                "--recovery",
                "local",
                "--fail-on-recovery",
                "--json",
                "--trace-dir",
                "runs",
            ]
        )
        == 1
    )
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["status"] == "recovered"
    device.act.reset_mock()
    device.observe.side_effect = [screen("open")]
    assert main(["replay", result["trace_path"], "--step-wait", "0"]) == 0
    assert [c.args[1].kind for c in device.act.call_args_list] == ["tap"]
    assert main(["compile", result["trace_path"], "-o", "generated.yaml"]) == 0
    assert "scroll" not in Path("generated.yaml").read_text()


def test_transient_inference_can_retry_before_acting(env, capsys):
    device, local, _ = env
    device.observe.side_effect = [screen(), screen(), screen(), screen("open")]
    local.predict.side_effect = [TimeoutError(), prediction()]
    assert (
        main(["run", "test.yaml", "--step-wait", "0", "--recovery", "local", "--retries", "1", "--json"]) == 0
    )
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["metrics"]["weigh_calls"] == 2 and result["attempts"] == 2
    assert result["previous_attempts"][0]["failure"]["code"] == "provider_transient"
    assert result["status"] == "recovered"


def test_invalid_allowlist_fails_before_connecting(env, capsys):
    Path("autocruise.toml").write_text('[recovery]\nallow=["tap"]')
    assert main(["run", "test.yaml", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["failure"]["category"] == "configuration"
    env[0].observe.assert_not_called()


def test_disallowed_scroll_cannot_be_enabled_by_cli_override(env, capsys):
    Path("autocruise.toml").write_text('[recovery]\nallow=["dismiss"]')
    env[0].observe.return_value = screen()
    assert (
        main(
            [
                "run",
                "test.yaml",
                "--json",
                "--step-wait",
                "0",
                "--recovery",
                "local",
                "--max-recovery-steps",
                "2",
            ]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)["results"][0]["failure"]["code"] == "no_allowed_recovery"
    env[1].predict.assert_not_called()
    env[0].act.assert_not_called()


def test_relaunch_error_cannot_be_ignored(env):
    Path("test.yaml").write_text(
        "name: example\napp: app\nsetup: {relaunch: true}\nsteps: [{tap: {id: open}}]"
    )
    env[0].relaunch_app.side_effect = ReinError("timeout", code="transport_error")
    result = run(env, screen("open"))
    assert result.failure.code == "setup_failed"
    env[0].observe.assert_not_called()
