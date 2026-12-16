"""Author, replay and recompile element-relative taps without physical input."""

import json
import math

import httpx
import pytest

from autocruise.core.models import DeviceInfo, Element, Frame, Observation
from autocruise.devices.rein import ReinClient
from autocruise.execution.replay import Replayer
from autocruise.scenarios.compiler import compile_document
from autocruise.scenarios.diagnostics import InvalidDocument
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.repair import repair_locator
from autocruise.scenarios.resolver import resolve_s0_action, resolve_step

DEVICE = DeviceInfo(serial="test", platform="ios", screen_width=393, screen_height=852)
ROW = Element(
    index=0, role="tap", id="trial", selector="trial", frame=Frame(x=16, y=248, width=361, height=44)
)


def scenario(path, tap="tap: {id: trial, at: {x: 0.097, y: 0.5}, timeout: 0s}"):
    path.write_text(f"name: Trial\nsteps:\n  - {tap}\n")
    return load_scenario(path)


@pytest.mark.parametrize("value", ["1", "-0.1", "true", "'0.2'", ".nan", ".inf", "null"])
def test_invalid_fraction_reports_axis(tmp_path, value):
    with pytest.raises(InvalidDocument) as err:
        scenario(tmp_path / "case.yaml", "tap: {id: trial, at: {x: " + value + ", y: 0}}")
    assert list(err.value.issues[0].field) == ["steps", 0, "tap", "at", "x"]


@pytest.mark.parametrize(
    "step",
    [
        "tap: {id: trial, at: {x: 0}}",
        "tap: {id: trial, at: [0, 0]}",
        "tap: {point: {x: 10, y: 22}, reason: canvas, at: {x: 0, y: 0}}",
        "type: {into: {id: trial, at: {x: 0, y: 0}}, text: test}",
        "expect: {visible: {id: trial, at: {x: 0, y: 0}}}",
    ],
)
def test_at_requires_tap_locator(tmp_path, step):
    with pytest.raises(InvalidDocument):
        scenario(tmp_path / "case.yaml", step)


def observation(elements):
    return Observation(step=1, screen_width=393, screen_height=852, elements=elements)


def run(case, elements, *, disconnect=False):
    sent = []
    traces = []

    def handle(request):
        assert request.method == "POST" and request.url.path == "/devices/test/tap"
        sent.append(json.loads(request.content))
        if disconnect:
            raise httpx.ReadTimeout("unknown")
        return httpx.Response(200, json={"value": {}})

    class Driver(ReinClient):
        def observe(self, device, step):
            return observation(elements)

    with Driver(transport=httpx.MockTransport(handle), post_action_delay=0) as client:
        result = Replayer().replay_scenario(case, DEVICE, client, on_step=traces.append)
    return result, sent, traces


def test_replay_and_round_trip(tmp_path):
    path = tmp_path / "case.yaml"
    case = scenario(path)
    result, sent, traces = run(case, [ROW])
    assert result.succeeded and sent == [{"x": 51, "y": 270}]
    (trace,) = traces
    action = trace.decision.action
    assert (action.x, action.y) == (51, 270)
    moved = ROW.model_copy(update={"frame": Frame(x=0, y=500, width=200, height=20)})
    replay, error = resolve_s0_action(trace, observation([moved]))
    assert not error and (replay.x, replay.y) == (19, 510)
    assert resolve_s0_action(trace, observation([ROW, moved]))[0] is None
    repair_locator(path, 0, trace)
    assert load_scenario(path).steps[0].at == action.at
    save_scenario(compile_document(traces, name="Compiled"), path)
    assert load_scenario(path).steps[0].at == action.at
    assert run(load_scenario(path), [moved])[1] == [{"x": 19, "y": 510}]


@pytest.mark.parametrize(
    "elements",
    [
        [],
        [ROW, ROW],
        [ROW.model_copy(update={"disabled": True})],
        [ROW.model_copy(update={"frame": None})],
        *[
            [ROW.model_copy(update={"frame": Frame(x=x, y=10, width=w, height=10)})]
            for x, w in [(0, 0), (0, -1), (0, math.inf), (math.nan, 10), (-20, 100), (392, 100), (0.1, 1)]
        ],
    ],
)
def test_invalid_target_never_sent(tmp_path, elements):
    result, sent, _ = run(scenario(tmp_path / "case.yaml"), elements)
    assert not result.succeeded and not sent


def test_no_resend_on_unknown_outcome(tmp_path):
    result, sent, traces = run(scenario(tmp_path / "case.yaml"), [ROW], disconnect=True)
    assert result.failure.code == "action_outcome_unknown"
    assert len(sent) == 1 and traces[0].action_error


def test_half_open_rounding_and_full_bounds(tmp_path):
    path = tmp_path / "case.yaml"
    case = scenario(path, "tap: {id: trial, at: {x: 0.9999, y: 0}}")
    assert not run(case, [ROW])[1]
    clipped = ROW.model_copy(update={"frame": Frame(x=-10, y=10, width=100, height=30)})
    step = scenario(path, "tap: {id: trial, at: {x: 0.1, y: 0}}").steps[0]
    action, error = resolve_step(step, observation([clipped]), strict_locators=True)
    assert error is None and (action.x, action.y) == (0, 10)


@pytest.mark.parametrize("role", ["tap", "dialog", "alert"])
def test_overlay_stops_before_dispatch(tmp_path, role):
    other = Element(index=1, role=role, frame=ROW.frame)
    result, sent, _ = run(scenario(tmp_path / "case.yaml"), [ROW, other])
    assert result.failure.code == "tap_obstructed" and not sent


def test_changed_device_geometry_stops_before_dispatch(tmp_path):
    case = scenario(tmp_path / "case.yaml")

    class Rotated:
        def observe(self, device, step):
            return observation([ROW]).model_copy(update={"screen_width": 852, "screen_height": 393})

        def act(self, *args):
            pytest.fail("stale position dispatched")

    result = Replayer().replay_scenario(case, DEVICE, Rotated())
    assert result.failure.code == "stale_target" and not result.metrics.actions


def test_trace_replay_recomputes_position(tmp_path):
    case = scenario(tmp_path / "case.yaml")
    _, _, traces = run(case, [ROW])
    moved = ROW.model_copy(update={"frame": Frame(x=0, y=300, width=200, height=20), "selector": "new"})
    actions = []

    class Moved:
        def observe(self, device, step):
            return observation([moved])

        def act(self, device, action, elements):
            actions.append((action.x, action.y))

    result = Replayer().replay_steps(traces, DEVICE, Moved())
    assert result.succeeded and actions == [(19, 310)]


def test_explicit_center_is_not_default(tmp_path):
    path = tmp_path / "case.yaml"
    case = scenario(path, "tap: {id: trial, at: {x: 0.5, y: 0.5}}")
    save_scenario(case, path)
    no_frame = ROW.model_copy(update={"frame": None})
    assert not run(load_scenario(path), [no_frame])[1]
    assert run(scenario(path, "tap: {id: trial}"), [no_frame])[1] == [{"selector": "trial"}]
