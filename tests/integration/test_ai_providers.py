"""Exercise real provider transports with synthetic devices and HTTP responses."""

import json
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from pydantic import ValidationError

from autocruise.ai.config import AIConfig
from autocruise.ai.privacy import is_remote
from autocruise.cli import main
from autocruise.cli.commands import doctor
from autocruise.core.models import DeviceInfo, Element, Observation
from autocruise.execution import runner

LOCAL = """
[ai.providers.fast]
type="weigh"
model="weigh-4b-base"
base_url="http://127.0.0.1:8100"
"""
CHAT = """
[ai.providers.chat]
type="openai-compatible"
model="demo"
base_url="http://localhost:8111/v1"
"""
REMOTE = CHAT.replace("http://localhost:8111", "https://model.example")
PERMIT = """
[ai.privacy]
allow_remote=true
"""
VISION = PERMIT + "allow_remote_screenshots=true\n"


def screen(*labels):
    return Observation(
        step=1,
        current_app="test",
        screenshot_bytes=b"screen",
        audio_pcm_bytes=b"sound",
        elements=[
            Element(index=i, role="input" if label == "field" else "button", id=label, text=label)
            for i, label in enumerate(labels)
        ],
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTOCRUISE_TOOLS_HOME", str(tmp_path / "tools"))
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    monkeypatch.delenv("WEIGH_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    dev = Mock()
    dev.list_devices.return_value = [DeviceInfo(serial="sim", platform="ios")]
    dev.resolve_device.return_value = dev.list_devices.return_value[0]
    dev.observe.return_value = screen("open")
    factory = Mock(side_effect=lambda **kw: nullcontext(dev))
    monkeypatch.setattr(runner, "ReinClient", factory)
    monkeypatch.setattr(doctor, "ReinClient", factory)
    calls = []

    def handle(self, request):
        calls.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "weigh-4b-base"}]})
        if request.url.path == "/v1/decisions":
            return httpx.Response(
                200,
                json={
                    "answers": [
                        {
                            "name": "done",
                            "probability": 1 if len(json.loads(request.content)["questions"]) == 2 else 0,
                        },
                        {"name": "action", "choice": "scroll_down", "confidence": 0.99},
                    ]
                },
            )
        assert request.url.path == "/v1/chat/completions"
        system = json.loads(request.content)["messages"][0]["content"]
        payload = {"kind": "done"}
        if "verification oracle" in system:
            payload = {"passed": True, "reason": "visible"}
        elif "triage" in system:
            payload = {"category": "app_bug", "summary": "test", "next_action": "inspect"}
        elif "Allowed choices" in system:
            payload = {"kind": "scroll_down"}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(payload)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    Path("scenarios").mkdir()
    Path("scenarios/case.yaml").write_text("name: test\nsteps: [{tap: {id: open}}]")
    return dev, calls


def invoke(capsys, *args, rc=0):
    code = main([*args, "--json"])
    streams = capsys.readouterr()
    assert code == rc, streams
    assert "must-not-leak" not in streams.err + streams.out
    return json.loads(streams.out)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "http://localhost", "http://[::1]"])
def test_loopback(url):
    assert not is_remote(url)


@pytest.mark.parametrize(
    "url", ["http://192.168.1.2", "https://localhost.example", "https://example.com", "http://0.0.0.0"]
)
def test_other_hosts(url):
    assert is_remote(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://user:pw@localhost",
        "http://localhost?token=abc",
        "file:///a",
        "https://localhost\\@example.org",
    ],
)
def test_invalid_endpoints(url):
    with pytest.raises(ValueError):
        is_remote(url)


@pytest.mark.parametrize("route", ["missing", [], ["chat", "chat"], ["chat", "fast"], True])
def test_validate_routes(route):
    with pytest.raises(ValidationError):
        AIConfig(
            recovery=route,
            providers={
                "fast": {"type": "weigh", "model": "test"},
                "chat": {"type": "gemini", "model": "demo"},
            },
        )


def test_profile_can_disable_all_ai(env, capsys):
    dev, calls = env
    Path("autocruise.toml").write_text(
        '[ai]\nrecovery="chat"\nverification="chat"' + REMOTE + "\n[profiles.ci.ai]\nenabled=false"
    )
    invoke(capsys, "run", "--profile", "ci")
    invoke(capsys, "explore", "Goal", "--profile", "ci", rc=1)
    invoke(capsys, "run", "--profile", "ci", "--recovery", "local", rc=1)
    assert not calls
    assert dev.observe.call_count == 1


def test_remote_weigh_denied_even_in_local_mode(env, capsys):
    Path("autocruise.toml").write_text('[ai]\nexploration="fast"' + LOCAL.replace("127.0.0.1", "example.org"))
    data = invoke(capsys, "explore", "Goal", rc=1)
    assert "allow_remote" in data["failure"]["message"]
    assert not env[1]
    env[0].observe.assert_not_called()


def test_explore_defaults_to_local(env, capsys):
    result = invoke(capsys, "explore", "Goal")["results"][0]
    assert result["ai"]["calls"] == 1 and result["ai"]["remote_calls"] == 0
    assert len(json.loads(env[1][0].content)["questions"]) == 2


def test_recovery_then_verification(env, capsys):
    dev, calls = env
    Path("autocruise.toml").write_text('[ai]\nrecovery="fast"\nverification="chat"' + LOCAL + CHAT)
    Path("scenarios/case.yaml").write_text(
        "name: test\nsteps:\n- tap: {id: open}\n- vision: {prompt: Check heading}"
    )
    dev.observe.side_effect = [screen(), screen(), screen("open"), screen("heading")]
    result = invoke(capsys, "run", "--step-wait", "0", "--trace-dir", "runs")["results"][0]
    assert result["status"] == "recovered"
    assert [r.url.port for r in calls] == [8100, 8111]
    (question,) = json.loads(calls[0].content)["questions"]
    assert [c["value"] for c in question["choices"]] == ["scroll_up", "scroll_down", "escalate"]
    assert "authorization" not in calls[1].headers
    assert result["ai"]["providers"]["fast"]["input_tokens"] is None
    assert result["ai"]["providers"]["chat"]["output_tokens"] == 3
    assert result["ai"]["providers"]["chat"]["roles"] == {"verification": 1}
    assert result["ai"]["remote_calls"] == 0
    assert json.loads(Path(result["trace_path"]).with_name("meta.json").read_text()) == result


def test_text_only_redacts_history_and_screen(env, capsys):
    dev, calls = env
    Path("autocruise.toml").write_text('[ai]\nrecovery="chat"' + REMOTE + PERMIT)
    Path("scenarios/case.yaml").write_text(
        "name: test\nsteps:\n- type: {into: {id: field}, text: private-text}\n- tap: {id: open}"
    )
    dev.observe.side_effect = [
        screen("field"),
        screen("private-text"),
        screen("private-text"),
        screen("open"),
    ]
    result = invoke(capsys, "run", "--step-wait", "0")["results"][0]
    assert result["ai"]["remote_calls"] == 1
    assert len(calls) == 1
    assert b"private-text" not in calls[0].content
    assert b"redacted" in calls[0].content and b"image_url" not in calls[0].content
    assert dev.act.call_args_list[0].args[1].text == "private-text"


def test_remote_vision_requires_image_permission(env, capsys):
    dev, calls = env
    Path("scenarios/case.yaml").write_text("name: test\nsteps: [{vision: {prompt: Check}}]")
    config = '[ai]\nverification="chat"' + REMOTE
    Path("autocruise.toml").write_text(config + PERMIT)
    invoke(capsys, "run", rc=1)
    dev.observe.assert_not_called()
    Path("autocruise.toml").write_text(config + VISION)
    invoke(capsys, "run")
    assert len(calls) == 1 and b"image_url" in calls[0].content


def test_triage_uses_own_route_and_preserves_failure(env, capsys):
    dev, calls = env
    Path("autocruise.toml").write_text('[ai]\ntriage="chat"' + REMOTE + PERMIT)
    dev.observe.return_value = screen("other")
    result = invoke(capsys, "run", "--step-wait", "0", "--triage", rc=1)["results"][0]
    assert result["failure"]["code"] == "target_missing"
    assert result["triage"]["summary"] == "test"
    assert result["ai"]["providers"]["chat"]["roles"] == {"triage": 1}
    assert b"image_url" not in calls[0].content


@pytest.mark.parametrize("limit", ["max_calls", "max_remote_calls"])
def test_call_limit_is_enforced_before_transport(env, capsys, limit):
    Path("autocruise.toml").write_text(
        '[ai]\nexploration="chat"' + REMOTE + PERMIT + f"[ai.limits]\n{limit}=0"
    )
    result = invoke(capsys, "explore", "Goal", rc=1)["results"][0]
    assert result["failure"]["code"] == "ai_call_limit"
    assert result["ai"]["calls"] == 0
    assert not env[1]


def test_doctor_does_not_observe_device(env, capsys):
    dev, calls = env
    Path("autocruise.toml").write_text(LOCAL + CHAT)
    assert invoke(capsys, "doctor")["ai"]["calls"] == 0
    assert [r.method for r in calls] == ["GET"]
    assert invoke(capsys, "doctor", "--test-ai")["ai"]["calls"] == 2
    dev.observe.assert_not_called()
    dev.act.assert_not_called()
    assert all(b"image_url" not in r.content for r in calls)


def test_doctor_missing_credentials(env, capsys, monkeypatch):
    monkeypatch.delenv("CUSTOM_KEY", raising=False)
    Path("autocruise.toml").write_text(CHAT + 'api_key_env="CUSTOM_KEY"')
    result = invoke(capsys, "doctor", rc=1)
    assert "CUSTOM_KEY" in result["checks"][-1]["message"]
    assert not env[1]


@pytest.mark.parametrize(
    ("provider", "host"), [("openai", "api.openai.com"), ("gemini", "generativelanguage.googleapis.com")]
)
def test_sdk_endpoint_and_accounting(env, capsys, monkeypatch, provider, host):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ignored.example")
    monkeypatch.setenv("TEST_KEY", "synthetic")
    Path("autocruise.toml").write_text(
        f"""[ai]
exploration="cloud"
[ai.providers.cloud]
type="{provider}"
model="test"
api_key_env="TEST_KEY"
"""
        + PERMIT
    )
    requests = []

    def handle(self, request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "fake",
                "created": 1,
                "model": "test",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"kind":"done"}'},
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        )

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    result = invoke(capsys, "explore", "Goal")["results"][0]
    (request,) = requests
    assert request.url.host == host
    assert request.headers["authorization"] == "Bearer synthetic"
    assert b"image_url" not in request.content
    assert result["ai"]["providers"]["cloud"]["input_tokens"] == 12


def test_no_escalation_on_provider_failure(env, capsys, monkeypatch):
    Path("autocruise.toml").write_text('[ai]\nexploration=["fast","chat"]' + LOCAL + CHAT)
    calls = []

    def handle(self, request):
        calls.append(request)
        return httpx.Response(401, json={"error": "must-not-leak"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    result = invoke(capsys, "explore", "Goal", rc=1)["results"][0]
    assert len(calls) == 1
    assert result["failure"]["category"] == "provider"


def test_no_redirect_to_other_host(env, capsys, monkeypatch):
    Path("autocruise.toml").write_text('[ai]\nexploration="chat"' + CHAT)
    calls = []

    def handle(self, request):
        calls.append(request)
        return httpx.Response(307, headers={"Location": "https://external.example"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    invoke(capsys, "explore", "Goal", rc=1)
    assert len(calls) == 1


def test_limit_spans_retries(env, capsys, monkeypatch):
    dev, _ = env
    dev.observe.return_value = screen()
    Path("autocruise.toml").write_text(
        '[ai]\nrecovery="fast"' + LOCAL + '[ai.limits]\nmax_calls=1\nrequest_timeout="2s"'
    )
    calls = []

    def handle(self, request):
        calls.append(request)
        raise httpx.ReadTimeout("timeout")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    result = invoke(capsys, "run", "--step-wait", "0", "--retries", "2", rc=1)["results"][0]
    assert len(calls) == result["metrics"]["weigh_calls"] == result["ai"]["calls"] == 1
    assert calls[0].extensions["timeout"]["read"] == 2
    assert result["attempts"] == 2
    assert result["failure"]["code"] == "ai_call_limit"


def test_studio_uses_project_provider_and_limits(env, tmp_path):
    import time

    from fastapi.testclient import TestClient

    from autocruise.studio import StudioSettings, create_app

    dev, calls = env
    dev.observe.side_effect = [screen(), screen(), screen("open")]
    Path("autocruise.toml").write_text('[defaults]\ntimeout="0s"\n[ai]\nrecovery="fast"' + LOCAL)
    settings = StudioSettings(
        workspace_dir=tmp_path, scenarios_dir=tmp_path / "scenarios", runs_dir=tmp_path / "runs"
    )
    with TestClient(create_app(settings)) as client:
        job_id = client.post("/api/scenarios/case.yaml/replay", json={}).raise_for_status().json()["job_id"]
        for _ in range(100):
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["status"] != "running":
                break
            time.sleep(0.01)
        assert job["status"] == "done", job["logs"]
        assert job["result"]["ai"]["providers"]["fast"]["calls"] == 1
        assert client.get("/api/runs").json()[0]["ai"] == job["result"]["ai"]
    assert calls[0].url.port == 8100
