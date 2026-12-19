"""Inspect one complete observation with no device, external services or evidence files."""

from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from autocruise.core.models import DeviceInfo, Element, Frame, Observation
from autocruise.devices.rein import ReinError
from autocruise.studio import StudioSettings, create_app
from autocruise.studio.services import inspector
from autocruise.studio.services.leases import DeviceLeases


def select(client, serial="sim"):
    return (
        client.post("/api/v1/selections", json={"kind": "device", "target": serial}).raise_for_status().json()
    )


URL = "/api/v1/observations"


@pytest.fixture
def preview(tmp_path, monkeypatch):
    settings = StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs", rein_token="private-token")
    device = DeviceInfo(serial="sim", platform="ios", screen_width=360, screen_height=800)
    rein = Mock()
    rein.list_devices.return_value = [device]
    rein.resolve_device.return_value = device
    rein.observe.return_value = Observation(
        step=1,
        screenshot_bytes=b"frame",
        audio_pcm_bytes=b"private-audio",
        elements=[Element(index=0, id="settings", role="button", frame=Frame(x=1, y=2, width=40, height=20))],
    )
    monkeypatch.setattr(inspector, "ReinClient", lambda **kwargs: nullcontext(rein))
    with TestClient(create_app(settings)) as client:
        assert client.post(URL, json={"serial": "sim"}).status_code == 401
        assert client.get("/api/v1/devices").status_code == 401
        token = client.get("/api/v1/bootstrap", headers={"x-studio": "workbench"}).json()["token"]
        client.headers["Authorization"] = "Bearer " + token
        yield client, rein
    assert not any(path.is_file() for path in tmp_path.rglob("*"))


@pytest.mark.parametrize("resolution", ["logical", "native"])
def test_atomic_observation(preview, resolution):
    client, rein = preview
    listing = client.get("/api/v1/devices").raise_for_status()
    assert listing.json()[0]["serial"] == "sim"
    assert not rein.observe.called
    ticket = select(client)
    rein.reset_mock()
    response = client.post(URL, json={**ticket, "serial": "sim", "resolution": resolution}).raise_for_status()
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["source"] == "device" and result["id"] and result["captured_at"] > 0
    assert result["device"]["screen_width"] == 360
    assert result["elements"][0]["frame"]["width"] == 40
    assert b64decode(result["image"]) == b"frame"
    assert "audio" not in response.text and "private-token" not in response.text
    rein.resolve_device.assert_called_once_with("sim")
    rein.observe.assert_called_once_with(
        rein.resolve_device.return_value, 1, annotate=False, logical=resolution == "logical"
    )
    rein.act.assert_not_called()


def test_no_fallback_or_leaks(preview):
    client, rein = preview
    for body in [{}, {"serial": ""}, {"serial": "sim", "action": "tap"}]:
        assert client.post(URL, json=body).status_code == 422
    rein.resolve_device.side_effect = ReinError("private-device", code="not_found")
    response = client.post("/api/v1/selections", json={"kind": "device", "target": "missing"})
    assert response.status_code == 404 and "private-device" not in response.text
    assert not rein.observe.called
    rein.list_devices.side_effect = ReinError("private-transport")
    response = client.get("/api/v1/devices")
    assert response.status_code == 502 and "private-transport" not in response.text


def test_no_concurrent_reads(preview):
    client, rein = preview
    entered, release = Event(), Event()

    def block(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return Observation(step=1, screenshot_bytes=b"one")

    body = {"serial": "sim", **select(client)}
    rein.observe.side_effect = block
    with ThreadPoolExecutor() as pool:
        first = pool.submit(client.post, URL, json=body)
        try:
            assert entered.wait(2)
            duplicate = client.post(URL, json=body)
            assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "device_busy"
        finally:
            release.set()
        assert first.result().status_code == 200
    assert rein.observe.call_count == 1


def test_runner_can_take_over_after_pending_read():
    leases = DeviceLeases()
    started = Event()

    def execute():
        started.set()
        with leases.hold("sim", execution=True):
            return "executed"

    with ThreadPoolExecutor() as pool:
        with leases.preview("sim"):
            work = pool.submit(execute)
            assert started.wait(2)
            assert not work.done()
            with leases.preview("other"):
                pass
        assert work.result(timeout=2) == "executed"


def test_locators_use_only_submitted_snapshot(preview):
    client, rein = preview
    url = "/api/v1/locators"
    item = {"index": 4, "role": "tap", "id": "continue_button"}
    request = {"elements": [item], "selected": 4}
    response = client.post(url, json=request).raise_for_status()
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()[0]["yaml"] == "{ id: continue_button }"
    assert response.json()[0]["matches"] == [4]
    for change in ({"selected": 0}, {"elements": [item, item]}, {"image": "not needed"}):
        assert client.post(url, json=request | change).status_code == 422
    client.headers.pop("Authorization")
    assert client.post(url, json=request).status_code == 401
    assert not rein.mock_calls


def test_grant_scope_and_revocation(preview):
    client, rein = preview
    first, second = select(client), select(client)
    status = "/api/v1/selections/status"
    assert client.post(URL, json={"serial": "sim"}).status_code == 409
    assert client.post(URL, json={"serial": "other", **first}).status_code == 409
    assert client.post("/api/v1/selections/release", json=first).status_code == 204
    assert client.post(status, json=first).status_code == 409
    assert client.post(status, json=second).status_code == 204
    with client.app.state.capture.exclusive("sim"):
        assert client.post("/api/v1/previews", json=second).status_code == 409
    assert client.post(URL, json={**second, "serial": "sim"}).status_code == 409
    assert not rein.observe.called


def test_unavailable_before_headers(preview):
    client, _ = preview
    ticket = select(client)
    client.app.state.capture.providers.clear()
    url = "/api/v1/previews"
    assert client.post(url, json=ticket, headers={"origin": "https://other.test"}).status_code == 403
    for _ in range(2):
        response = client.post(url, json=ticket)
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "device_unavailable"
    client.headers.pop("Authorization")
    assert client.post(url, json=ticket).status_code == 401


def test_binary_delivery(preview, monkeypatch):
    import struct
    from uuid import UUID

    from autocruise.devices.capture import StreamEnded, VideoConfiguration, VideoPacket
    from autocruise.studio.api.previews import MEDIA

    client, _ = preview
    reader = Mock(generation=UUID(int=1))
    reader.read.side_effect = [
        TimeoutError(),
        VideoConfiguration(12, 24, b"config"),
        VideoPacket(-42, b"key", True),
        VideoPacket(5, b"delta"),
        StreamEnded("private"),
    ]
    monkeypatch.setattr(client.app.state.capture, "view", lambda *args, **kwargs: nullcontext(reader))
    response = client.post("/api/v1/previews", json=select(client)).raise_for_status()
    assert response.headers["content-type"] == MEDIA
    assert response.headers["cache-control"] == "no-store"
    data = response.content
    for expected in (
        b"\x03",
        struct.pack(">BQ16sII", 0, 0, reader.generation.bytes, 12, 24) + b"config",
        struct.pack(">Bq", 1, -42) + b"key",
        struct.pack(">Bq", 2, 5) + b"delta",
        b"\x04\x01",
    ):
        assert data.startswith(struct.pack(">I", len(expected)) + expected)
        data = data[4 + len(expected) :]
    assert not data


def test_handoff_drains_writes_before_action():
    leases = DeviceLeases()
    reserved = Event()

    def execute():
        with leases.reserve("sim", execution=True):
            reserved.set()
            leases.drain("sim")

    with ThreadPoolExecutor() as pool:
        with leases.delivery("sim", 0):
            work = pool.submit(execute)
            assert reserved.wait(2)
            assert not work.done()
            with leases.delivery("other", 0):
                pass
        work.result(timeout=2)
    assert not leases.writes


@pytest.mark.parametrize("stop", ["disconnect", "timeout", "revoke"])
def test_preview_stops_on_transport_loss(preview, monkeypatch, stop):
    from contextlib import contextmanager
    from time import monotonic

    import anyio

    from autocruise.devices.capture import VideoPacket
    from autocruise.studio.api import previews

    client, rein = preview
    coordinator = client.app.state.capture
    device = rein.resolve_device.return_value
    grant = coordinator.select(device, "http://127.0.0.1:7200")
    viewer = previews.Viewer(grant, device, monotonic() + 10)
    closed = Event()
    sent = []

    @contextmanager
    def view(*args, **kwargs):
        reader = Mock()
        reader.read.return_value = VideoPacket(0, b"media", True)
        try:
            yield reader
        finally:
            closed.set()

    async def receive():
        if stop == "disconnect":
            return {"type": "http.disconnect"}
        await anyio.sleep_forever()

    async def send(message):
        if message["type"] == "http.response.start":
            if stop == "revoke":
                coordinator.leases.invalidate("sim")
            return
        sent.append(message["body"])
        if stop == "timeout":
            await anyio.sleep_forever()

    monkeypatch.setattr(coordinator, "view", view)
    monkeypatch.setattr(previews, "WRITE_TIMEOUT", 0.1)
    release = Mock()
    response = previews.Preview(coordinator, viewer, release)
    anyio.run(response, {}, receive, send)
    assert closed.is_set() and not coordinator.leases.writes
    release.assert_called_once()
    if stop == "revoke":
        assert sent == [b"\x00\x00\x00\x02\x04\x02"]
    if stop == "timeout":
        assert len(sent) == 1


@pytest.mark.parametrize("reason", ["device_disconnected", "scrcpy_stream_ended", "helper_exited"])
def test_usb_loss_requires_fresh_selection(preview, monkeypatch, reason):
    from autocruise.devices.capture import StreamEnded

    client, _ = preview
    first, frozen = select(client), select(client)
    reader = Mock()
    reader.read.return_value = StreamEnded(reason)
    monkeypatch.setattr(client.app.state.capture, "view", lambda *args, **kwargs: nullcontext(reader))
    response = client.post("/api/v1/previews", json=first).raise_for_status()
    assert response.content == b"\x00\x00\x00\x02\x04\x02"
    for ticket in (first, frozen):
        assert client.post("/api/v1/selections/status", json=ticket).status_code == 409
    assert client.post("/api/v1/selections/status", json=select(client)).status_code == 204


def test_detailed_snapshot_exposes_only_display_fields(preview):
    from autocruise.devices.hierarchy import parse_hierarchy

    client, rein = preview
    obs = rein.observe.return_value
    node = {
        "role": "button",
        "id": "settings",
        "frame": obs.elements[0].frame.model_dump(),
        "visible": True,
        "enabled": True,
        "drawingOrder": 0,
    }
    obs.hierarchy = parse_hierarchy(
        {
            "elements": [{"nodePath": [0]}],
            "hierarchy": {"window": {"layer": 2, "id": 34}, "children": [node], "text": "private"},
        },
        obs.elements,
    )
    obs.fresh = True
    rein.observe_for_review.return_value = obs
    response = client.post(URL, json={**select(client), "serial": "sim", "detailed": True}).raise_for_status()
    assert response.json()["metadata"] == [{"drawing_order": 0, "window_layer": 2}]
    assert response.json()["fresh"]
    assert all(key not in response.text for key in ("private", "nodePath", "hierarchy", "window_id"))
    rein.observe.assert_not_called()


def test_target_is_read_only_scoped_and_bounded(preview):
    client, rein = preview
    ticket = select(client)

    def snapshot():
        return client.post(URL, json={**ticket, "serial": "sim"}).raise_for_status().json()["id"]

    key = snapshot()
    request = {**ticket, "snapshot": key, "point": {"x": 4, "y": 6}}

    def resolve(body):
        return client.post("/api/v1/targets", json=body).raise_for_status().json()

    assert resolve(request) == {
        "status": "resolved",
        "candidates": [0],
        "reasons": ["single_actionable_candidate"],
    }
    assert resolve({**request, **select(client)})["status"] == "stale"
    rein.observe.return_value.elements.append(
        Element(index=1, role="text", frame=Frame(x=1, y=2, width=40, height=20))
    )
    second = snapshot()
    assert resolve(request)["status"] == "resolved"
    assert resolve({**request, "snapshot": second})["status"] == "ambiguous"
    snapshot()
    assert resolve(request)["status"] == "stale"
    assert rein.observe.call_count == 3 and not rein.act.called
    client.post("/api/v1/selections/release", json=ticket).raise_for_status()
    assert client.post("/api/v1/targets", json=request).status_code == 409


def test_control_requires_live_permission_and_expires_on_release(preview, monkeypatch):
    from autocruise.devices.capture import VideoConfiguration, VideoPacket
    from autocruise.studio.api import previews

    client, rein = preview
    factory = Mock(wraps=previews.Viewer)
    observed = []

    def create(*args):
        observed.append(factory(*args))
        return observed[-1]

    monkeypatch.setattr(previews, "Viewer", create)
    ticket = select(client)
    v = observed[0]
    url = "/api/v1/controls"
    frame = {"stream": "c" * 32, "config": 1, "packet": 1, "width": 360, "height": 800}
    begin = {**ticket, "frame": frame}
    assert client.post(url, json=begin).status_code == 409
    v.streaming = True
    v.frames.observe(frame["stream"], VideoConfiguration(360, 800, b"config"))
    v.frames.observe(frame["stream"], VideoPacket(1, b"key", True))
    permission = client.post(url, json=begin).raise_for_status().json()
    gesture = {"kind": "tap", "start": {"x": 0.25, "y": 0.5}}
    command = {**permission, "frame": frame, "sequence": 1, "gesture": gesture}
    route = url + "/input"
    assert client.post(route, json={**command, "control": ticket["grant"]}).status_code == 409
    assert client.post(route, json={**command, "serial": "other"}).status_code == 422
    assert client.post(route, json=command, headers={"Authorization": "Bearer wrong"}).status_code == 401
    rein.send_gesture.assert_not_called()
    response = client.post(route, json=command)
    assert response.status_code == 204 and response.headers["X-Control-Through"] == "1"
    rein.send_gesture.assert_called_once_with("sim", (90, 400), None, 0)
    assert client.post(route, json=command).status_code == 409
    assert client.post(url + "/release", json=permission).status_code == 204
    assert client.post(route, json=command).status_code == 409
    assert rein.send_gesture.call_count == 1


@pytest.mark.parametrize("outcome", ["restart", "revoke", "timeout"])
def test_restart_while_previous_preview_closes(preview, monkeypatch, outcome):
    from contextlib import contextmanager
    from time import monotonic, sleep
    from uuid import uuid4

    from autocruise.devices.capture import StreamEnded
    from autocruise.studio.api import previews

    client, rein = preview
    viewers = []
    factory = previews.Viewer

    def create(*args):
        viewers.append(factory(*args))
        return viewers[-1]

    monkeypatch.setattr(previews, "Viewer", create)
    ticket = select(client)
    url = "/api/v1/previews"
    closing = Event()
    finish = Event()
    generations = []

    @contextmanager
    def view(*args, **kwargs):
        reader = Mock(generation=uuid4())
        reader.read.return_value = StreamEnded("private")
        generations.append(reader.generation)
        yield reader
        if len(generations) == 1:
            closing.set()
            assert finish.wait(5)

    monkeypatch.setattr(client.app.state.capture, "view", view)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(client.post, url, json=ticket)
        try:
            assert closing.wait(2)
            if outcome == "timeout":
                monkeypatch.setattr(previews, "RESTART_TIMEOUT", 0.05)
                assert client.post(url, json=ticket).status_code == 409
                assert viewers[0].restart is None
                assert viewers[0].streaming
            else:
                second = pool.submit(client.post, url, json=ticket)
                deadline = monotonic() + 2
                while viewers[0].restart is None and monotonic() < deadline:
                    sleep(0.005)
                assert viewers[0].restart is not None
                assert client.post(url, json=ticket).status_code == 409
                assert not second.done()
                if outcome == "revoke":
                    client.post("/api/v1/selections/release", json=ticket).raise_for_status()
            assert len(generations) == 1
        finally:
            finish.set()
        first.result(timeout=2).raise_for_status()
        if outcome != "timeout":
            assert second.result(timeout=2).status_code == (200 if outcome == "restart" else 409)
    assert len(generations) == (2 if outcome == "restart" else 1)
    assert not viewers[0].streaming and viewers[0].restart is None
    rein.send_gesture.assert_not_called()


def test_stop_without_http_disconnect_only_ends_matching_preview(preview, monkeypatch):
    from contextlib import contextmanager
    from queue import Queue
    from uuid import uuid4

    client, rein = preview
    ticket = select(client)
    url = "/api/v1/previews"
    reads = Queue()
    resume = Queue()

    @contextmanager
    def view(*args, **kwargs):
        def read(timeout):
            reads.put(True)
            resume.get(timeout=3)
            raise TimeoutError

        reader = Mock(generation=uuid4())
        reader.read.side_effect = read
        yield reader

    monkeypatch.setattr(client.app.state.capture, "view", view)
    previous = uuid4().hex
    with ThreadPoolExecutor(max_workers=1) as pool:
        for _ in range(2):
            current = uuid4().hex
            stream = pool.submit(client.post, url, json={**ticket, "preview_id": current})
            reads.get(timeout=2)
            client.post(url + "/stop", json={**ticket, "preview_id": previous}).raise_for_status()
            resume.put(True)
            reads.get(timeout=2)  # The delayed stop did not terminate this reader.
            client.post(url + "/stop", json={**ticket, "preview_id": current}).raise_for_status()
            resume.put(True)
            stream.result(timeout=2).raise_for_status()
            previous = current
    rein.send_gesture.assert_not_called()


@pytest.mark.parametrize("suffix", ["", " --team <TEAM_ID>"])
@pytest.mark.parametrize("managed", [True, False])
def test_selection_explains_missing_ios_agent(preview, suffix, managed, monkeypatch):
    monkeypatch.setattr(inspector, "is_managed", lambda *args: managed)
    client, rein = preview
    rein.resolve_device.side_effect = ReinError("no matching iOS agent; run rein setup ios" + suffix)
    response = client.post("/api/v1/selections", json={"kind": "device", "target": "sim"})
    assert response.status_code == (409 if managed else 502)
    assert response.json()["error"]["code"] == ("ios_setup_required" if managed else "device_unavailable")
    message = response.json()["error"]["message"]
    assert ("autocruise rein" in message) == managed
    assert "rein setup ios" + suffix.replace("<TEAM_ID>", "ABCDE12345") in message
    assert ("--team" in message) == bool(suffix)
    rein.observe.assert_not_called()


def test_ios_setup_requires_managed_rein_and_matching_target(preview, monkeypatch, tmp_path):
    from autocruise.studio.api import ios_setup

    client, rein = preview
    monkeypatch.setenv("AUTOCRUISE_TOOLS_HOME", str(tmp_path / "tools"))
    monkeypatch.setattr(ios_setup, "sys", Mock(platform="darwin"))
    monkeypatch.setattr(ios_setup, "is_managed", lambda *args: False)
    teams = Mock(return_value=["ABCDE12345"])
    monkeypatch.setattr(ios_setup, "development_teams", teams)
    build = Mock()
    monkeypatch.setattr(ios_setup, "build", build)
    monkeypatch.setattr(ios_setup, "installed", lambda tool: {"dir": "managed"})
    url = "/api/v1/devices/ios/setup"
    signing = "/api/v1/devices/ios/signing"
    request = {"serial": "phone", "team": "ABCDE12345", "prefix": "io.rein.agent"}
    assert client.get(signing).status_code == 403
    assert client.post(url, json=request).status_code == 403
    teams.assert_not_called()
    monkeypatch.setattr(ios_setup, "is_managed", lambda *args: True)
    assert client.get(signing).json() == {"teams": ["ABCDE12345"]}
    for invalid in ({"team": "wrong"}, {"prefix": "../agent"}, {"args": ["--force"]}, {"team": None}):
        assert client.post(url, json=request | invalid).status_code == 422
    assert client.post(url, json=request).status_code == 409
    rein.list_devices.return_value = [DeviceInfo(serial="phone", platform="ios", kind="device")]
    assert client.post(url, json={"serial": "phone"}).status_code == 409
    with ios_setup.lock("rein", "ios-setup"):
        assert client.post(url, json=request).status_code == 409
    build.assert_not_called()
    assert client.post(url, json=request).status_code == 204
    build.assert_called_once_with(tmp_path / "tools/managed/bin/rein", ios_setup.IOSSetup(**request))
    rein.list_devices.return_value = [DeviceInfo(serial="sim", platform="ios", kind="simulator")]
    assert client.post(url, json={"serial": "sim"}).status_code == 204
    rein.resolve_device.assert_not_called()
    (tmp_path / "tools/rein.ios-setup").unlink()


def test_ios_build_keeps_xcode_output_private(monkeypatch, tmp_path):
    from autocruise.studio.api import ios_setup
    from autocruise.studio.errors import Problem

    process = Mock(returncode=1)
    process.communicate.return_value = (None, b"Signing failed for private-account")
    popen = Mock(return_value=nullcontext(process))
    monkeypatch.setattr(ios_setup.subprocess, "Popen", popen)
    agent = tmp_path / "rein"
    with pytest.raises(Problem) as failure:
        ios_setup.build(agent, ios_setup.IOSSetup(serial="phone", team="ABCDE12345", prefix="io.rein.agent"))
    assert popen.call_args.args[0] == [
        agent,
        "setup",
        "ios",
        "--team",
        "ABCDE12345",
        "--bundle-prefix",
        "io.rein.agent",
    ]
    assert "private-account" not in str(failure.value)
    assert "certificate" in str(failure.value)
