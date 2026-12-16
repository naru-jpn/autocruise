"""Exercise rein's optional per-observation structure without a device."""

import httpx
import pytest

from autocruise.core.models import Action, DeviceInfo
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.execution.policy import ReplayConfig, recovery_permission

DEVICE = DeviceInfo(serial="test", platform="android")


def client(handler):
    return ReinClient(base_url="http://rein.test", transport=httpx.MockTransport(handler))


def payload(wrapper=False):
    frame = {"x": 1, "y": 1, "width": 100, "height": 80}
    parent = {"type": "Panel", "role": "dialog", "frame": frame}
    child = {"type": "Button", "role": "tap", "id": "close", "frame": frame}
    button = dict(**child, enabled=True, visible=True, drawingOrder=0, children=[{"text": "Close"}])
    inner = {"type": "Wrapper", "children": [button], "value": "private"} if wrapper else button
    return {
        "elements": [
            dict(**parent, nodePath=[]),
            dict(
                **child, nodePath=[0, 0] if wrapper else [0], text="Close", selector="#close", parent_index=0
            ),
        ],
        "hierarchy": dict(
            **parent,
            enabled=True,
            visible=True,
            children=[inner],
            window={"id": 5, "layer": 0, "focused": False},
        ),
    }


@pytest.mark.parametrize("wrapper", [True, False])
def test_direct_parent_only(wrapper):
    def handler(req):
        assert req.url.params["include"] == "hierarchy"
        return httpx.Response(200, json={"value": payload(wrapper)})

    with client(handler) as rein:
        obs = rein.observe(DEVICE, 1, hierarchy=True)
    tree = obs.hierarchy
    assert tree.parent(0) is None and tree.source(-1) is None
    assert tree.parent(1).type == ("Wrapper" if wrapper else "Panel")
    assert tree.source(1).drawing_order == 0
    assert tree.source(1).window.layer == 0 and tree.source(1).window.focused is False
    assert obs.elements[1].parent_index == (None if wrapper else 0)
    assert "private" not in repr(tree)
    assert "hierarchy" not in obs.model_dump()
    assert "nodePath" not in obs.model_dump_json()
    denied = recovery_permission(ReplayConfig(fallback="s1"), Action(kind="tap", target=1), obs.elements)
    assert denied == ("ambiguous_dismiss" if wrapper else None)


@pytest.mark.parametrize(
    "change",
    [
        {"nodePath": [False]},
        {"nodePath": [-1]},
        {"nodePath": [2]},
        {"nodePath": []},
        {"nodePath": None},
        {"id": "other"},
        {"disabled": True},
        {"frame": {"x": 2, "y": 2, "width": 2, "height": 3}},
    ],
)
def test_invalid_mapping(change):
    data = payload()
    data["elements"][1].update(change)
    with (
        client(lambda req: httpx.Response(200, json={"value": data})) as rein,
        pytest.raises(ReinError) as err,
    ):
        rein.observe(DEVICE, 1, hierarchy=True)
    assert err.value.code == "invalid_hierarchy"


def test_recheck_capability_on_reconnect():
    capabilities = iter([["freshTree"], ["gesture"]])

    def handler(req):
        if req.url.path.endswith("/status"):
            return httpx.Response(200, json={"value": {"ready": True, "features": next(capabilities)}})
        assert req.url.path.endswith("/observe")
        return httpx.Response(200, json={"value": payload(), "fresh": req.url.params.get("fresh") == "1"})

    with client(handler) as rein:
        assert rein.observe_for_review(DEVICE, 1).fresh
        assert not rein.observe_for_review(DEVICE, 2).fresh


def test_legacy_host_ignores_include():
    def handler(req):
        if req.url.path.endswith("/status"):
            return httpx.Response(404)
        assert "fresh" not in req.url.params
        return httpx.Response(200, json={"value": {"elements": [{"role": "tap", "parent_index": 0}]}})

    with client(handler) as rein:
        obs = rein.observe_for_review(DeviceInfo(serial="ios", platform="ios"), 1)
    assert not obs.fresh and obs.hierarchy is None and obs.elements[0].parent_index is None


@pytest.mark.parametrize("status", [200, 501])
def test_no_silent_downgrade(status):
    requests = []

    def handler(req):
        requests.append(req)
        assert req.method == "GET" and req.url.params["fresh"] == "1"
        return httpx.Response(status, json={"value": payload(), "fresh": 1})

    with client(handler) as rein, pytest.raises(ReinError):
        rein.observe(DEVICE, 1, fresh=True, hierarchy=True)
    assert len(requests) == 1
