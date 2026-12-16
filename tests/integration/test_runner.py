"""CLI and Studio replay the same input through the same device boundary."""

import json
import time
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from autocruise.cli import main
from autocruise.core.models import DeviceInfo, Element, Observation
from autocruise.execution import runner
from autocruise.studio import StudioSettings, create_app


@pytest.mark.parametrize("locked", [False, True])
@pytest.mark.parametrize("gate", [True, False])
def test_replay_parity(tmp_path, monkeypatch, locked, gate):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    device = Mock()
    device.resolve_device.return_value = DeviceInfo(serial="sim", platform="ios")
    device.observe.side_effect = lambda device, step: Observation(
        step=step,
        elements=[Element(index=0, role="tap", text="Delete", id="remove")],
        screenshot_bytes=b"image",
        current_app="com.example.tasks",
    )

    client_factory = Mock(side_effect=lambda **kwargs: nullcontext(device))
    monkeypatch.setattr(runner, "ReinClient", client_factory)
    for provider in ("WeighClient", "create_system2"):
        monkeypatch.setattr(runner, provider, Mock(side_effect=AssertionError("Unexpected AI call")))
    (tmp_path / "autocruise.toml").write_text(
        '[profiles.locked]\nrein_url="http://localhost:8123"\nread_only=true\nextra_deny_words=["Delete"]\n'
    )
    if gate:
        with (tmp_path / "autocruise.toml").open("a") as f:
            f.write("[quality]\nfail_on_skipped_checks=true\n")
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    (scenarios / "case.yaml").write_text(
        "name: remove\nsteps:\n  - tap: {id: remove}\n  - vision: {prompt: Check screen}\n"
    )
    args = ["run", "scenarios/case.yaml", "--report", "result.json"]
    if locked:
        args.extend(["--profile", "locked"])
    assert main(args) == int(locked or gate)
    result = json.loads((tmp_path / "result.json").read_text())["results"][0]
    settings = StudioSettings(workspace_dir=tmp_path, scenarios_dir=scenarios, runs_dir=tmp_path / "runs")
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/scenarios/case.yaml/replay", json={"profile": "locked"} if locked else {}
        )
        job_id = response.raise_for_status().json()["job_id"]
        deadline = time.monotonic() + 3
        while True:
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] != "running":
                break
            assert time.monotonic() < deadline
            time.sleep(0.01)
        entry = client.get("/api/runs").json()[0]
        assert entry["quality"] == result["quality"]
    assert job["status"] == "done", job["logs"]
    assert result["quality"]["passed"] == bool(locked or not gate)
    for key in (
        "succeeded",
        "status",
        "stop_reason",
        "steps",
        "s0_steps",
        "quality",
        "verification",
        "failure",
    ):
        assert job["result"][key] == result[key]
    assert job["step_states"]["0"]["status"] == ("failed" if locked else "passed")
    if locked:
        assert [call.kwargs["base_url"] for call in client_factory.call_args_list] == [
            "http://localhost:8123"
        ] * 2
    assert device.act.call_count == (0 if locked else 2)


def test_partial_session_cleanup(tmp_path, monkeypatch):
    local = Mock()
    monkeypatch.setattr(runner, "WeighClient", Mock(return_value=local))
    monkeypatch.setattr(runner, "create_system2", Mock(side_effect=RuntimeError("vision unavailable")))
    engine = runner.Runner.from_project(
        tmp_path,
        runner.Connection(
            s2_provider="openai-compatible", s2_base_url="http://localhost:8100/v1", s2_model="demo"
        ),
        policy=runner.ReplayConfig(fallback="hybrid"),
    )
    with pytest.raises(RuntimeError, match="vision unavailable"), engine.replay_session():
        pytest.fail("session should not start")
    local.close.assert_called_once_with()


def test_retry_reports_final_attempt(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    device = Mock()
    device.resolve_device.return_value = DeviceInfo(serial="sim", platform="ios")
    device.observe.side_effect = [
        Observation(step=1, elements=elements, screenshot_bytes=b"image", current_app="com.example.tasks")
        for elements in ([], [Element(index=0, role="tap", text="Open", id="open")])
    ]
    monkeypatch.setattr(runner, "ReinClient", lambda **kwargs: nullcontext(device))
    (tmp_path / "case.yaml").write_text("name: open\nsteps:\n  - tap: {id: open}\n")
    assert main(["run", "case.yaml", "--step-wait", "0", "--retries", "1", "--report", "result.json"]) == 0
    results = json.loads((tmp_path / "result.json").read_text())["results"]
    assert [result["status"] for result in results] == ["passed"]
    assert device.observe.call_count == 2
    assert device.act.call_count == 1
