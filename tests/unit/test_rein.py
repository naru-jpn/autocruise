"""Unit tests for `autocruise.devices.rein`."""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from autocruise.core.models import Action, ActionOutcome, DeviceInfo, Element, Frame
from autocruise.devices.rein import ReinClient, ReinError


def _mock_client(handler, **kwargs) -> ReinClient:
    return ReinClient(
        base_url="http://rein.test",
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_resolve_device_populates_screen_info() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/devices":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "serial": "emulator-5554",
                            "platform": "android",
                            "kind": "emulator",
                            "state": "device",
                            "model": "Pixel 8",
                        }
                    ]
                },
            )
        if request.url.path == "/devices/emulator-5554/info":
            return httpx.Response(
                200,
                json={
                    "value": {
                        "platform": "android",
                        "model": "Pixel 8",
                        "screen": {"width": 1080, "height": 2400, "scale": 1},
                    }
                },
            )
        return httpx.Response(404)

    with _mock_client(handler, token="secret") as client:
        dev = client.resolve_device()
        assert dev.serial == "emulator-5554"
        assert dev.platform == "android"
        assert dev.screen_width == 1080
        assert dev.screen_height == 2400


def test_resolve_device_ambiguous_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": [
                    {"serial": "dev-1", "platform": "android", "state": "device"},
                    {"serial": "dev-2", "platform": "ios", "state": "booted"},
                ]
            },
        )

    with _mock_client(handler) as client:
        with pytest.raises(ReinError) as exc_info:
            client.resolve_device()
        assert exc_info.value.code == "ambiguous_device"


def test_observe_uses_atomic_endpoint_with_annotate_and_ios_app() -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/devices/ios-1/observe":
            return httpx.Response(
                200,
                json={
                    "value": {
                        "elements": [
                            {
                                "role": "tap",
                                "type": "Button",
                                "text": "Wi-Fi",
                                "selector": 'text="Wi-Fi"',
                                "frame": {"x": 10, "y": 20, "width": 100, "height": 40},
                            }
                        ],
                        "screenshot": base64.b64encode(b"\xff\xd8\xffFAKEJPEG").decode("ascii"),
                        "mediaType": "image/jpeg",
                        "currentApp": "com.apple.Preferences",
                    }
                },
            )
        return httpx.Response(404)

    device = DeviceInfo(serial="ios-1", platform="ios", screen_width=390, screen_height=844)
    with _mock_client(handler, app="com.apple.Preferences") as client:
        obs = client.observe(device, step=1)

    assert len(seen_requests) == 1
    assert len(obs.elements) == 1
    assert obs.elements[0].index == 0
    assert obs.elements[0].text == "Wi-Fi"
    assert obs.screenshot_bytes == b"\xff\xd8\xffFAKEJPEG"
    assert obs.image_media_type == "image/jpeg"
    assert obs.current_app == "com.apple.Preferences"

    req = seen_requests[0]
    assert req.url.params["annotate"] == "1"
    assert req.url.params["logical"] == "1"
    assert req.url.params["format"] == "jpeg"
    assert req.url.params["quality"] == "75"
    assert req.url.params["app"] == "com.apple.Preferences"


def test_act_tap_prefers_frame_center_and_falls_back_to_selector() -> None:
    recorded: list[tuple[str, dict, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append((request.url.path, json.loads(request.content), dict(request.url.params)))
        return httpx.Response(
            200,
            json={
                "value": {},
                "after": {
                    "stable": True,
                    "changed": False,
                    "currentApp": "com.android.settings",
                    "elements": [],
                },
            },
        )

    device = DeviceInfo(serial="dev-1", platform="android", screen_width=1000, screen_height=2000)
    elements = [
        Element(index=0, role="tap", text="Save", selector='text="Save"'),
        Element(
            index=1,
            role="tap",
            text="Icon",
            selector='text="Icon"',
            frame=Frame(x=100, y=200, width=40, height=60),
        ),
    ]

    # Default (wait_after=False): no `?after=elements` query, prefers frame center when present
    with _mock_client(handler, post_action_delay=0.0) as client:
        out0 = client.act(device, Action(kind="tap", target=0), elements)
        out1 = client.act(device, Action(kind="tap", target=1), elements)

    assert recorded[0] == ("/devices/dev-1/tap", {"selector": 'text="Save"'}, {})
    assert recorded[1] == ("/devices/dev-1/tap", {"x": 120, "y": 230}, {})
    assert out0 is None and out1 is None

    # Opt-in wait_after=True: sends `?after=elements` and parses ActionOutcome
    with _mock_client(handler, wait_after=True) as client:
        outcome = client.act(device, Action(kind="tap", target=0), elements)

    assert recorded[2][2]["after"] == "elements"
    assert isinstance(outcome, ActionOutcome)
    assert outcome.stable is True
    assert outcome.changed is False
    assert outcome.current_app == "com.android.settings"


def test_act_scroll_and_ios_back_fallback() -> None:
    recorded: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        recorded.append((request.url.path, body))
        if request.url.path.endswith("/key"):
            return httpx.Response(
                501,
                json={"error": {"code": "unsupported", "message": "back unsupported"}},
            )
        return httpx.Response(200, json={"value": {}})

    device = DeviceInfo(serial="ios-1", platform="ios", screen_width=400, screen_height=800)
    with _mock_client(handler) as client:
        client.act(device, Action(kind="scroll_down"), [])
        client.act(device, Action(kind="back"), [])

    assert recorded[0][0] == "/devices/ios-1/swipe"
    assert recorded[0][1]["fromY"] == 600
    assert recorded[0][1]["toY"] == 200
    assert recorded[1][0] == "/devices/ios-1/key"
    assert recorded[2][0] == "/devices/ios-1/swipe"
    assert recorded[2][1]["fromX"] < recorded[2][1]["toX"]


def test_act_type_uses_type_into_when_selector_available() -> None:
    recorded: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"value": {}})

    device = DeviceInfo(serial="dev-1", platform="android")
    elements = [Element(index=0, role="input", selector="type=EditText")]
    with _mock_client(handler) as client:
        client.act(device, Action(kind="type", target=0, text="hello"), elements)

    assert recorded == [("/devices/dev-1/type-into", {"selector": "type=EditText", "text": "hello"})]


def test_observe_grid_and_act_tap_xy() -> None:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/devices/dev-1/observe":
            return httpx.Response(
                200,
                json={
                    "value": {
                        "elements": [],
                        "screenshot": base64.b64encode(b"IMG").decode("ascii"),
                        "mediaType": "image/jpeg",
                        "currentApp": "com.example.tasks",
                    }
                },
            )
        if request.url.path == "/devices/dev-1/tap":
            return httpx.Response(
                200,
                json={
                    "value": {},
                    "after": {"stable": True, "changed": True, "currentApp": "com.example.tasks"},
                },
            )
        return httpx.Response(404)

    device = DeviceInfo(serial="dev-1", platform="android", screen_width=1080, screen_height=2400)
    with _mock_client(handler, grid=100, wait_after=True) as client:
        obs = client.observe(device, step=1)
        outcome = client.act(device, Action(kind="tap_xy", x=540.4, y=1200.6), obs.elements)

    assert seen_requests[0].url.params["grid"] == "100"
    assert json.loads(seen_requests[1].content) == {"x": 540, "y": 1201}
    assert outcome is not None and outcome.changed is True


def test_setup_uses_public_app_routes_and_reports_errors():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(503 if request.url.path.endswith("open-url") else 200, json={"value": {}})

    with _mock_client(handler) as client:
        client.relaunch_app("sim", "example")
        with pytest.raises(ReinError):
            client.open_url("sim", "example://start")
    assert paths == [
        "/devices/sim/apps/example/terminate",
        "/devices/sim/apps/example/activate",
        "/devices/sim/open-url",
    ]


@pytest.mark.parametrize("platform,transport", [("ios", True), ("ios", False), ("android", True)])
def test_observation_leaves_transport_recovery_to_rein(platform, transport):
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            msg = 'agent: GET /screenshot: Get "http://agent/screenshot": EOF' if transport else "bad frame"
            return httpx.Response(500, json={"error": {"code": "internal", "message": msg}})
        return httpx.Response(200, json={"fresh": True, "value": {"elements": []}})

    device = DeviceInfo(serial="phone", platform=platform)
    with _mock_client(handler) as client:
        with pytest.raises(ReinError):
            client.observe(device, 1, fresh=True)
        assert len(requests) == 1
        assert requests[0].url.params.get_list("fresh") == ["1"]


def test_inspector_scopes_only_foreground_ios_app():
    phone = DeviceInfo(serial="test", platform="ios")
    states = iter(["foreground", "background"])
    observed = []

    def handler(request):
        assert request.method == "GET"
        if request.url.path == "/devices/test/apps/org.example.demo/state":
            return httpx.Response(200, json={"value": {"state": next(states)}})
        assert request.url.path == "/devices/test/observe"
        observed.append(request.url.params.get("app"))
        return httpx.Response(200, json={"value": {}})

    with _mock_client(handler) as client:
        assert not client.inspect_foreground("test", "../invalid")
        assert client.inspect_foreground("test", "org.example.demo")
        client.observe(phone, 1)
        assert not client.inspect_foreground("test", "org.example.demo")
        client.observe(phone, 2)
    assert observed == ["org.example.demo", None]
