"""Session lifecycle over the mounted API with a deterministic device."""

import json
import time
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from autocruise.core.models import DeviceInfo, Element, Observation
from autocruise.execution import runner
from autocruise.studio import StudioSettings, create_app
from autocruise.studio.services import sessions
from autocruise.studio.services.documents import revision

BASE = "/api/v1/sessions"
PATH = "scenarios/example.yaml"
TEXT = "name: example\nsteps:\n- tap: {id: open}\n- tap: {id: next}\n"


def screen(step, keys="open next"):
    return Observation(
        step=step,
        screenshot_bytes=b"private-frame",
        elements=[
            Element(index=i, role="button", id=key, text="private-text") for i, key in enumerate(keys.split())
        ],
    )


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOCRUISE_PROFILE", raising=False)
    device = Mock()
    device.resolve_device.return_value = DeviceInfo(serial="sim", platform="ios")
    device.observe.side_effect = lambda device, step: screen(step)
    monkeypatch.setattr(runner, "ReinClient", lambda **kw: nullcontext(device))
    settings = StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs")
    app = create_app(settings)
    (tmp_path / PATH).write_text(TEXT)
    with TestClient(app) as client:
        token = client.get("/api/v1/bootstrap", headers={"x-studio": "workbench"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        yield client, device


def start(client, text=TEXT, **kwargs):
    response = client.post(BASE, json={"path": PATH, "revision": revision(text.encode()), **kwargs})
    assert response.status_code == 202, response.text
    return BASE + "/" + response.json()["latest"]["session_id"]


def until(client, url, state):
    deadline = time.monotonic() + 3
    while True:
        event = client.get(url).raise_for_status().json()["latest"]
        if event["state"] == state:
            return event
        assert time.monotonic() < deadline and event["state"] not in sessions.TERMINAL, event
        time.sleep(0.005)


def journal(client, url, after=0):
    response = client.get(url + "/events", params={"after": after}).raise_for_status()
    assert "text/event-stream" in response.headers["content-type"]
    assert "private-" not in response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_run(studio, tmp_path):
    client, device = studio
    url = start(client)
    final = until(client, url, "completed")
    assert final["result"] == "passed" and not final["debug"]
    assert device.observe.call_count == device.act.call_count == 2
    events = journal(client, url)
    assert [e["seq"] for e in events] == list(range(1, final["seq"] + 1))
    assert journal(client, url, 3) == events[3:]
    assert client.post(url + "/resume").status_code == 409
    folder = tmp_path / "runs" / final["session_id"]
    assert [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()] == events
    meta = json.loads(next(folder.rglob("meta.json")).read_text())
    assert Path(meta["trace_path"]).exists()
    assert len(client.get("/api/v1/runs").json()["items"]) == 1
    assert client.get(url + "/events", headers={"Authorization": "Bearer bad"}).status_code == 401


def test_step_is_one_authored_flow(studio, tmp_path, monkeypatch):
    client, device = studio
    monkeypatch.setattr(sessions, "HISTORY", 4)
    flow = tmp_path / "flows/nav.yaml"
    flow.parent.mkdir()
    flow.write_text(TEXT)
    url = start(client, mode="debug", source="name: example\nsteps: [{include: nav}, {tap: {id: next}}]")
    assert until(client, url, "paused")["index"] == 0
    assert not device.observe.called
    flow.write_text("broken")
    (tmp_path / PATH).write_text("broken")
    assert client.post(url + "/step").is_success
    paused = until(client, url, "paused")
    assert paused["completed_steps"] == 1
    assert (paused["index"], paused["parent_index"], device.act.call_count) == (2, 1, 2)
    assert client.get(BASE).json()[0]["latest"] == paused
    assert client.post(url + "/resume").is_success
    final = until(client, url, "completed")
    assert final["completed_steps"] == 2
    assert final["debug"] and device.act.call_count == 3
    assert journal(client, url) == [final]
    assert "event: reset" in client.get(url + "/events").text
    assert not list((tmp_path / "runs").iterdir())


def test_stop_paused_and_exclusion(studio, tmp_path):
    client, device = studio
    url = start(client, mode="step")
    until(client, url, "paused")
    assert device.act.call_count == 1
    frame = client.get(url + "/steps/0/frame")
    assert frame.content == b"private-frame"
    assert frame.headers["cache-control"] == "no-store"
    assert client.post(url + "/observations").is_success
    assert client.get(url + "/steps/1/frame").status_code == 404
    assert client.post(BASE, json={"path": PATH, "revision": revision(TEXT.encode())}).status_code == 409
    alias = start(client, serial="alias")
    assert until(client, alias, "error")["error"] == "device_busy"
    assert client.post(url + "/stop").is_success
    assert until(client, url, "stopped")["result"] is None
    assert client.get(url + "/steps/0/frame").status_code == 404
    assert not list((tmp_path / "runs").iterdir())
    until(client, start(client), "completed")


def test_stop_while_observing(studio):
    client, device = studio
    entered, release = Event(), Event()

    def observe(device, step):
        entered.set()
        release.wait(3)
        return screen(step)

    device.observe.side_effect = observe
    url = start(client)
    assert entered.wait(2)
    try:
        assert client.post(url + "/stop").json()["latest"]["state"] == "stopping"
    finally:
        release.set()
    until(client, url, "stopped")
    assert not device.act.called


def test_intervention_after_pause(studio, tmp_path):
    client, device = studio
    entered, release = Event(), Event()

    def act(*args):
        entered.set()
        release.wait(3)

    device.act.side_effect = act
    url = start(client)
    assert entered.wait(2)
    try:
        assert client.post(url + "/pause").json()["latest"]["state"] == "pausing"
    finally:
        release.set()
    event = until(client, url, "paused")
    assert not event["debug"]
    api = next(r.app for r in client.app.routes if getattr(r, "path", None) == "/api/v1")
    api.state.sessions.get(event["session_id"]).intervene()
    client.post(url + "/resume").raise_for_status()
    final = until(client, url, "completed")
    assert final["debug"] and final["intervened"]
    assert "manual.intervention" in next((tmp_path / ".studio-debug").glob("*.jsonl")).read_text()
    assert not list((tmp_path / "runs").iterdir())


def test_resume_invalidates_cached_screen(studio, tmp_path):
    client, device = studio
    (tmp_path / "handlers").mkdir()
    (tmp_path / "handlers/modal.yaml").write_text("""name: modal
when: {visible: {id: popup}}
steps:
- tap: {id: close}
- expect: {hidden: {id: popup}, timeout: 0s}
""")
    (tmp_path / "autocruise.toml").write_text('[defaults]\nhandlers=["modal"]')
    device.observe.side_effect = [screen(1), screen(2), screen(3, "popup close"), screen(4), screen(5)]
    url = start(client, mode="step")
    until(client, url, "paused")
    assert device.observe.call_count == 2
    client.post(url + "/resume").raise_for_status()
    assert until(client, url, "completed")["result"] == "passed"
    assert [c.args[2][c.args[1].target].id for c in device.act.call_args_list] == ["open", "close", "next"]
    assert "handler.detected" in [e["kind"] for e in journal(client, url)]


@pytest.mark.parametrize("mode", ["run", "debug"])
def test_secret(studio, tmp_path, monkeypatch, mode):
    client, _ = studio
    text = "name: entry\nsteps:\n- type: {into: {id: open}, secret: PASSWORD}"
    (tmp_path / PATH).write_text(text)
    monkeypatch.setenv("PASSWORD", "private-value")
    url = start(client, text, mode=mode)
    if mode == "debug":
        until(client, url, "paused")
        assert client.post(url + "/observations").status_code == 403
        assert client.get(url + "/observations/0/screen").status_code == 404
        assert client.post("/api/v1/observations", json={"serial": "sim"}).status_code == 409
        client.post(url + "/resume").raise_for_status()
    assert until(client, url, "completed")["result"] == "passed"
    assert client.get(url).json()["evidence_suppressed"]
    assert client.get(url + "/steps/0/frame").status_code == 404
    assert not any(client.get(url + "/steps/0").json().values())
    journal(client, url)
    assert not list(tmp_path.rglob("*.jsonl"))
    assert not list(tmp_path.rglob("*.jpg"))


def test_retry_is_one_session(studio, tmp_path):
    client, device = studio
    (tmp_path / "autocruise.toml").write_text('[defaults]\nretries=1\ntimeout="0s"')
    device.observe.side_effect = [screen(1, "next"), screen(2), screen(3)]
    url = start(client)
    final = until(client, url, "completed")
    assert (final["attempt"], final["result"]) == (2, "passed")
    assert final["completed_steps"] == 2 and final["failed_step"] is None
    assert client.get(url + "/steps/0/frame?attempt=1").status_code == 404
    events = journal(client, url)
    assert len({e["run_id"] for e in events if e["kind"] == "run.started"}) == 2
    assert "retry.scheduled" in [e["kind"] for e in events]
    meta = json.loads(next((tmp_path / "runs").glob("*/*-retry-1/meta.json")).read_text())
    assert Path(meta["previous_attempts"][0]["trace_path"]).is_file()


def test_reject_stale_or_draft_run(studio):
    client, device = studio
    body = {"path": PATH, "revision": "old"}
    assert client.post(BASE, json=body).status_code == 412
    assert client.post(BASE, json={**body, "source": TEXT}).status_code == 422
    assert not device.resolve_device.called


def test_observation_is_explicit_and_read_only(studio):
    client, device = studio
    url = start(client, mode="debug")
    until(client, url, "paused")
    for n in (1, 2):
        response = client.post(url + "/observations").raise_for_status().json()
        assert response["latest"]["observation"] == n
        result = client.get(f"{url}/observations/{n}/screen").raise_for_status().json()
        assert result["source"] == "session" and result["id"] == url.split("/")[-1] + f"-{n}"
        assert result["elements"][0]["id"] == "open"
        assert client.get(f"{url}/observations/{n - 1}/screen").status_code == 404
        assert client.post("/api/v1/observations", json={"serial": "sim"}).status_code == 409
        assert client.get(f"{url}/observations/{n}").content == b"private-frame"
        assert client.get(f"{url}/observations/{n - 1}").status_code == 404
    assert not device.act.called and device.observe.call_count == 2
    client.post(url + "/resume").raise_for_status()
    until(client, url, "completed")
    assert device.observe.call_count == 4
    assert client.post(url + "/observations").status_code == 409


def test_stop_wait(studio):
    client, device = studio
    url = start(
        client, mode="debug", source="name: slow\nsteps: [{expect: {visible: {id: absent}, timeout: 30s}}]"
    )
    until(client, url, "paused")
    client.post(url + "/resume").raise_for_status()
    deadline = time.monotonic() + 2
    while client.get(url).json()["latest"]["kind"] != "wait.started":
        assert time.monotonic() < deadline
    client.post(url + "/stop").raise_for_status()
    until(client, url, "stopped")
    assert not device.act.called


@pytest.mark.parametrize("point", ["retry.scheduled", "handler.detected"])
def test_no_dispatch_after_cancellation(studio, tmp_path, monkeypatch, point):
    client, device = studio
    if point == "retry.scheduled":
        (tmp_path / "autocruise.toml").write_text('[defaults]\nretries=1\ntimeout="0s"')
        device.observe.side_effect = lambda device, step: screen(step, "missing")
    else:
        (tmp_path / "handlers").mkdir()
        (tmp_path / "handlers/modal.yaml").write_text("""name: modal
when: {visible: {id: open}}
steps:
- tap: {id: next}
""")
        (tmp_path / "autocruise.toml").write_text('[defaults]\nhandlers=["modal"]')
    emit = sessions.Execution.emit

    def cancel(self, kind, **fields):
        emit(self, kind, **fields)
        if kind == point:
            self.command("stop")

    monkeypatch.setattr(sessions.Execution, "emit", cancel)
    url = start(client)
    assert until(client, url, "stopped")["attempt"] == 1
    assert device.observe.call_count == 1 and not device.act.called
    assert not list((tmp_path / "runs").iterdir())


def test_stop_inference(studio, tmp_path):
    from autocruise.execution.control import ExecutionCancelled, ExecutionControl
    from autocruise.execution.policy import ReplayConfig
    from autocruise.execution.replay import Replayer
    from autocruise.scenarios.loader import load_scenario

    _, device = studio
    control = ExecutionControl()
    local, remote = Mock(), Mock()
    device.observe.side_effect = lambda device, step: screen(step, "absent")

    def predict(*args, **kwargs):
        control.stop()

    local.predict.side_effect = predict
    with pytest.raises(ExecutionCancelled):
        Replayer(ReplayConfig(fallback="hybrid")).replay_scenario(
            load_scenario(tmp_path / PATH, root=tmp_path),
            device.resolve_device(),
            device,
            system1=local,
            system2=remote,
            control=control,
        )
    assert local.predict.called and not remote.decide.called and not device.act.called


def test_failed_is_a_result(studio, tmp_path):
    client, _ = studio
    text = "name: failed\nsteps: [{expect: {visible: {id: missing}, timeout: 0s}}]"
    (tmp_path / PATH).write_text(text)
    final = until(client, start(client, text), "completed")
    assert final["result"] == "failed" and not final["error"]
    assert final["failed_step"] == 0 and final["completed_steps"] == 0
    assert final["failure_code"]
    frame = BASE + "/" + final["session_id"] + "/steps/0/frame"
    assert client.get(frame + "?side=last").is_success
    assert client.get(frame + "?side=after").status_code == 404
    assert client.get("/api/v1/runs").json()["items"][0]["status"] == "failed"


def test_debug_stops_before_setup(studio):
    client, device = studio
    url = start(client, mode="debug", source="app: com.example.tasks\n" + TEXT)
    until(client, url, "paused")
    assert not device.activate_app.called
    client.post(url + "/stop").raise_for_status()
    until(client, url, "stopped")
    assert not device.activate_app.called


def test_readiness_explains_missing_secret_before_device_access(studio, tmp_path, monkeypatch):
    client, device = studio
    monkeypatch.delenv("MISSING_AUTOTEST_SECRET", raising=False)
    text = "name: Test\nsteps:\n  - type: {into: focused, secret: MISSING_AUTOTEST_SECRET}\n"
    (tmp_path / PATH).write_text(text)
    result = client.post(BASE, json={"path": PATH, "revision": revision(text.encode())})
    assert result.status_code == 422
    assert "MISSING_AUTOTEST_SECRET" in result.json()["error"]["message"]
    device.resolve_device.assert_not_called()


def test_invalid_saved_file_cannot_run(studio):
    client, device = studio
    url = "/api/v1/documents/" + PATH
    headers = {"If-Match": client.get(url).headers["etag"]}
    saved = client.put(
        url, headers=headers, json={"source": "steps: [", "allow_invalid": True}
    ).raise_for_status()
    result = client.post(BASE, json={"path": PATH, "revision": saved.json()["revision"], "mode": "run"})
    assert result.status_code == 422
    device.resolve_device.assert_not_called()


def test_preview_handoff_through_debug_and_stop(studio):
    from contextlib import contextmanager

    from autocruise.devices.capture import StreamEnded

    client, rein = studio
    selected = rein.resolve_device.return_value
    coordinator = client.app.state.capture
    endpoint = "http://127.0.0.1:7200"
    calls = []

    class Provider:
        @contextmanager
        def prepare(self, device, plan):
            calls.append("prepared")
            try:
                yield self
            finally:
                calls.append("released")

        def video(self, emit):
            return nullcontext()

    coordinator.providers["ios"] = Provider()
    grant = coordinator.select(selected, endpoint)
    with coordinator.view(grant, selected) as standalone:
        url = start(client, mode="debug")
        paused = until(client, url, "paused")
        assert isinstance(standalone.read(0), StreamEnded)
        follow = coordinator.select(selected, endpoint, execution=paused["session_id"])
        with coordinator.view(follow, selected) as viewer:
            assert calls == ["prepared"]
            client.post(url + "/stop").raise_for_status()
            until(client, url, "stopped")
            assert isinstance(viewer.read(0), StreamEnded)
            assert calls == ["prepared", "released"]
    assert not rein.act.called


def test_reject_audio_without_source_before_resolving_device(studio):
    client, rein = studio
    draft = "name: audio\nsteps:\n- expect: {audio: {active: true}}"
    response = client.post(
        BASE, json={"path": PATH, "revision": revision(TEXT.encode()), "source": draft, "mode": "debug"}
    )
    assert response.status_code == 422 and "audio source" in response.text
    rein.resolve_device.assert_not_called()


def test_target_bound_to_current_paused_screen(studio):
    client, device = studio
    device.resolve_device.return_value = DeviceInfo(
        serial="sim", platform="ios", screen_width=100, screen_height=200
    )
    url = start(client, mode="debug")
    until(client, url, "paused")
    client.post(url + "/observations").raise_for_status()
    sid = url.split("/")[-1]
    request = {"session": sid, "snapshot": f"{sid}-1", "point": {"x": 10, "y": 20}}

    def resolve():
        return client.post("/api/v1/targets", json=request).raise_for_status().json()

    assert resolve()["status"] == "unmatched"
    client.post(url + "/observations").raise_for_status()
    assert resolve()["status"] == "stale"
    assert device.observe.call_count == 2 and not device.act.called
    client.post(url + "/stop").raise_for_status()


def test_step_review_observes_once_and_never_moves_the_cursor(studio):
    client, device = studio

    def shot(n):
        return screen(n).model_copy(update={"screenshot_bytes": str(n).encode()})

    device.observe.side_effect = [shot(n) for n in range(4)]
    url = start(client, mode="step")
    assert until(client, url, "paused")["completed_steps"] == 1
    client.post(url + "/observations").raise_for_status()
    assert client.get(url + "/steps/0/frame?side=before").content == b"0"
    assert client.get(url + "/steps/0/frame?side=after").content == b"1"
    assert client.get(url + "/steps/1/frame").status_code == 404
    assert device.act.call_count == 1 and device.observe.call_count == 2
    client.post(url + "/step").raise_for_status()
    assert until(client, url, "completed")["completed_steps"] == 2
    assert client.get(url + "/steps/1/frame?side=before").content == b"2"
    assert client.get(url + "/steps/1/frame?side=after").content == b"3"
    assert device.act.call_count == 2
    assert not client.get("/api/v1/runs").json()["items"]


def test_run_review_reuses_observations_and_rejects_unrelated_files(studio, tmp_path):
    client, device = studio
    url = start(client)
    until(client, url, "completed")
    assert device.observe.call_count == 2
    assert client.get(url + "/steps/0/frame?side=after").is_success
    assert client.get(url + "/steps/1/frame?side=after").status_code == 404
    run = client.get("/api/v1/runs").json()["items"][0]["id"]
    review = client.get("/api/v1/runs/review", params={"run": run}).raise_for_status().json()
    assert review["path"] == PATH and review["source_hash"] == revision(TEXT.encode())
    assert [s["source_step"] for s in review["steps"]] == [1, 2]

    def image(name):
        return client.get("/api/v1/runs/image", params={"run": run, "image": name})

    assert image("frames/0001.jpg").content == b"private-frame"
    assert image("../session.json").status_code == 404
    assert client.get("/api/v1/runs/review", params={"run": "../"}).status_code == 404
    (tmp_path / "runs" / run / "frames/0088.jpg").symlink_to(tmp_path / PATH)
    assert image("frames/0088.jpg").status_code == 404
