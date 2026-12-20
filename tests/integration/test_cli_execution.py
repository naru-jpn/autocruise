"""Exercise the CLI from argument parsing through real trace and report files."""

import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest

from autocruise.cli import main
from autocruise.core.models import Action, DeviceInfo, Element, Observation, S1Prediction
from autocruise.execution import runner


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    device = Mock()
    device.resolve_device.return_value = DeviceInfo(serial="sim", platform="ios", model="Test phone")
    device.observe.side_effect = lambda device, step: Observation(
        step=step,
        elements=[Element(index=0, id="open", role="button", text="Open")],
        screenshot_bytes=b"frame",
    )
    device.act.return_value = None
    monkeypatch.setattr(runner, "ReinClient", Mock(side_effect=lambda **kw: nullcontext(device)))
    for provider in ("WeighClient", "create_system2"):
        monkeypatch.setattr(runner, provider, Mock(side_effect=AssertionError("unexpected AI connection")))
    Path("cases/sub").mkdir(parents=True)
    Path("suites").mkdir()
    Path("autocruise.toml").write_text(
        '[project]\nscenarios_dir="cases"\n[profiles.safe]\nread_only=true\nextra_deny_words=["Open"]\n'
    )
    Path("cases/a.yaml").write_text("name: first\nsteps:\n  - tap: {id: open}\n")
    Path("cases/sub/b.json").write_text(json.dumps({"name": "second", "steps": [{"back": {}}]}))
    Path("suites/test.yml").write_text(
        "name: suite\nprofile: safe\nrecovery: local\nai_assert: on\nscenarios: ['cases/*.yaml']\n"
    )
    return device


@pytest.mark.parametrize("paths", [[], ["cases"], ["cases/a.yaml", "cases/sub/b.json"]])
def test_run_batch(project, capsys, paths):
    assert main(["run", *paths, "--json", "--report", "reports/run.json", "--junit", "reports/run.xml"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data == json.loads(Path("reports/run.json").read_text())
    assert [r["goal"] for r in data["results"]] == ["first", "second"]
    assert len(ElementTree.parse("reports/run.xml").findall(".//testcase")) == 2
    runner.ReinClient.assert_called_once()
    assert project.act.call_count == 2
    assert main(["lint"]) == 0
    assert "cases/sub/b.json" in capsys.readouterr().out


def test_suite_policy_and_overrides(project, capsys):
    args = ["run", "suites/test.yml", "--recovery", "none", "--ai-assert", "off"]
    assert main(args) == 1
    out = capsys.readouterr().out
    assert "safe" in out and "read_only_blocked" in out
    project.act.assert_not_called()
    assert main([*args, "--profile", "default", "--quiet"]) == 0
    assert capsys.readouterr().out == ""
    project.act.assert_called_once()


def test_suite_opens_selected_providers(project, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    Path("autocruise.toml").write_text("[ai.privacy]\nallow_remote=true\nallow_remote_screenshots=true")
    local, vision = Mock(), Mock()
    monkeypatch.setattr(runner, "WeighClient", local)
    monkeypatch.setattr(runner, "create_system2", vision)
    assert (
        main(
            [
                "run",
                "suites/test.yml",
                "--profile",
                "default",
                "--provider",
                "gemini",
                "--model",
                "demo",
                "--verbose",
            ]
        )
        == 0
    )
    streams = capsys.readouterr()
    assert "Recovery  local" in streams.out and "AI checks  on" in streams.out
    assert "Step 01" in streams.err
    local.assert_called_once()
    vision.assert_called_once_with(
        "gemini",
        model="demo",
        api_key="fake",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )


@pytest.mark.parametrize(
    "args,hint",
    [
        (["run", "Open settings"], "autocruise explore"),
        (["replay", "cases/a.yaml"], "autocruise run"),
        (["run", "sample.jsonl"], "autocruise replay"),
        (["run", "cases/a.yaml", "missing.yaml"], "missing.yaml"),
        (["run", "--var", "invalid"], "KEY=VALUE"),
        (["run", "--retries", "-1"], "non-negative"),
    ],
)
def test_invalid_input_never_connects(project, capsys, args, hint):
    assert main(args) == 1
    assert hint in capsys.readouterr().err
    runner.ReinClient.assert_not_called()


def test_failed_step_only_links_saved_evidence(project, capsys):
    project.observe.side_effect = None
    project.observe.return_value = Observation(step=1, screenshot_bytes=b"frame")
    args = ["run", "cases/a.yaml", "--step-wait", "0", "--no-color"]
    assert main(args) == 1
    text = capsys.readouterr().out
    assert "id: open" in text and "Screenshot" not in text and "\033" not in text
    assert main([*args, "--trace-dir", "traces", "--quiet"]) == 1
    streams = capsys.readouterr()
    assert streams.out == ""
    frame = Path(streams.err.split("Screenshot  ")[1].strip())
    assert frame.read_bytes() == b"frame"


def test_explore_compile_run_replay(project, monkeypatch, capsys):
    remote = Mock()
    remote.decide.side_effect = [Action(kind="tap", target=0), Action(kind="done")]
    monkeypatch.setattr(runner, "create_system2", Mock(return_value=remote))
    assert (
        main(
            [
                "explore",
                "Open",
                "--mode",
                "remote",
                "--provider",
                "openai-compatible",
                "--base-url",
                "http://127.0.0.1:8001/v1",
                "--model",
                "demo",
                "--trace-dir",
                "runs",
                "--run-id",
                "example",
                "--json",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)["results"][0]
    assert result["status"] == "passed"
    trace = Path(result["trace_path"])
    assert trace.is_file()
    assert main(["compile", str(trace), "-o", "generated.yaml"]) == 0
    assert main(["run", "generated.yaml", "--step-wait", "0"]) == 0
    assert main(["replay", str(trace.parent), "--step-wait", "0"]) == 0
    assert project.act.call_count == 3


def test_local_only_exploration(project, monkeypatch, capsys):
    local = Mock()
    local.predict.return_value = S1Prediction(done_prob=1, action="back", action_confidence=0)
    monkeypatch.setattr(runner, "WeighClient", Mock(return_value=local))
    assert main(["explore", "Check home", "--mode", "local", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["succeeded"]
    local.close.assert_called_once()


def test_invalid_project_file_is_caught_before_execution(project, capsys):
    Path("cases/sub/invalid.yaml").write_text("name: broken\nsteps: [{action: typo}]\n")
    assert main(["run"]) == 1
    message = capsys.readouterr().err
    assert "invalid.yaml" in message and "steps.0.action" in message
    runner.ReinClient.assert_not_called()


def test_missing_provider_credentials(project, capsys, monkeypatch):
    from autocruise.ai.providers.vision import create_system2

    monkeypatch.setattr(runner, "create_system2", create_system2)
    Path("autocruise.toml").write_text("[ai.privacy]\nallow_remote=true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    assert main(["explore", "Open", "--mode", "remote", "--provider", "gemini", "--model", "demo"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    runner.ReinClient.assert_not_called()


def test_missing_target_suggests_only_unique_matches(project, capsys):
    project.observe.side_effect = None
    screen = Observation(
        step=1,
        elements=[
            Element(index=0, role="tap", text="バッテリー 100%", selector='text="バッテリー"'),
        ],
    )
    project.observe.return_value = screen
    Path("cases/battery.yaml").write_text("name: Battery\nsteps:\n  - tap: { text: バッテリー }\n")
    args = ["run", "cases/battery.yaml", "--step-wait", "0"]
    assert main(args) == 1
    text = capsys.readouterr().out
    assert "selector: 'text=\"バッテリー\"'" in text and "contains:" in text
    assert "100%" not in text
    screen.elements.append(Element(index=1, role="tap", text="バッテリー private"))
    assert main([*args, "--json"]) == 1
    failure = json.loads(capsys.readouterr().out)["results"][0]["failure"]
    assert failure["code"] == "target_missing"
    assert "selector:" in failure["message"] and "contains:" not in failure["message"]
    assert "private" not in failure["message"]
    project.act.assert_not_called()


@pytest.mark.parametrize(
    ("path", "body", "hint"),
    [
        (
            "cases/old.yaml",
            "steps:\n  - action: include\n    include: ../flows/home.yaml",
            "include: to_home",
        ),
        ("cases/old.yaml", "steps:\n  - action: tap\n    locator: { id: save }", "tap:"),
        ("suites/old.yaml", "schema_version: 1\nscenarios: [cases/a.yaml]", "recovery"),
    ],
)
def test_legacy_diagnostics_before_device_access(project, capsys, path, body, hint):
    Path(path).write_text("name: Old\n" + body)
    assert main(["lint", path]) == 1
    message = capsys.readouterr().err
    assert "Legacy" in message and hint in message and "docs/migration.md" in message
    assert message.count(path) == 1
    project.resolve_device.assert_not_called()


def test_dry_run_expands_flows_without_sessions_or_inputs(project, capsys, monkeypatch):
    Path("flows").mkdir()
    Path("flows/login.yaml").write_text("name: Login\nsteps:\n  - type: {into: focused, secret: TEST_PASS}\n")
    Path("cases/a.yaml").write_text(
        "name: Login\nsteps:\n  - include: login\n  - expect: {visible: {id: home}, timeout: 2s}\n"
    )
    monkeypatch.setenv("TEST_PASS", "hidden-value")
    args = [
        "run",
        "suites/test.yml",
        "--profile",
        "default",
        "--recovery",
        "none",
        "--ai-assert",
        "off",
        "--dry-run",
        "--app",
        "test.app",
        "--retries",
        "2",
        "--json",
    ]
    assert main(args) == 0
    data = capsys.readouterr().out
    assert "hidden-value" not in data and "TEST_PASS" not in data
    plan = json.loads(data)
    assert plan["status"] == "planned" and "accepted" not in plan
    (scenario,) = plan["scenarios"]
    assert scenario["profile"] == "default" and scenario["app"] == "test.app"
    assert scenario["retries"] == 2 and scenario["suite"] == "suite"
    assert [s["action"] for s in scenario["steps"]] == ["type", "expect"]
    assert scenario["steps"][0]["source"] == "flows/login.yaml"
    assert scenario["steps"][1]["timeout_sec"] == 2
    assert main([*args, "--read-only"]) == 1
    monkeypatch.delenv("TEST_PASS")
    assert main(args) == 1
    assert not Path(".autocruise").exists()
    runner.ReinClient.assert_not_called()
    runner.WeighClient.assert_not_called()


def test_dry_run_does_not_write_run_artifacts(project, capsys):
    assert main(["run", "--dry-run"]) == 0
    assert "Dry run · 2 scenarios" in capsys.readouterr().out
    assert main(["run", "--dry-run", "--junit", "results.xml"]) == 1
    assert not Path("results.xml").exists()
    runner.ReinClient.assert_not_called()


def test_lint_collects_directory_and_path_errors(project, capsys):
    Path("cases/broken.yaml").write_text("name: Broken\nsteps: [")
    Path("cases/sub/old.yaml").write_text("name: Old\nsteps: [{action: back}]")
    assert main(["lint", "absent.yaml", "cases", "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["ok"]
    assert [e["path"] for e in result["errors"]] == ["absent.yaml", "cases/broken.yaml", "cases/sub/old.yaml"]
    assert [r["scenario_name"] for r in result["reports"]] == ["first", "second"]
    assert main(["lint", "cases"]) == 1
    output = capsys.readouterr()
    assert "broken.yaml" in output.err and "old.yaml" in output.err and "cases/a.yaml" in output.out
    runner.ReinClient.assert_not_called()


def test_lint_reports_all_invalid_suite_members(project, capsys):
    Path("cases/b.yaml").write_text("name: B\nsteps: [{missing: 1}]")
    Path("cases/c.yaml").write_text("name: C\nsteps: []")
    Path("suites/all.yaml").write_text("name: All\nscenarios: ['missing/*.yaml', 'cases/*.yaml']")
    assert main(["lint", "suites/all.yaml", "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert [Path(e["path"]).name for e in result["errors"]] == ["all.yaml", "b.yaml", "c.yaml"]
    assert result["reports"][0]["scenario_name"] == "first"
    assert main(["run", "suites/all.yaml"]) == 1
    runner.ReinClient.assert_not_called()
