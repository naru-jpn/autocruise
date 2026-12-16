"""Recording checkpoints never issue device commands. Swipe round trips into the driver."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from autocruise.core.models import DeviceInfo, Observation
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.scenarios.diagnostics import InvalidDocument
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.resolver import resolve_step
from autocruise.studio.errors import Problem
from autocruise.studio.services.recordings import Checkpoint, Recordings, RecordingWrite, ReviewItem
from autocruise.studio.state import StudioSettings


def sample(path, duration="300ms", x="0.8"):
    path.write_text(
        f"name: Example\nsteps:\n  - swipe: {{from: {{x: {x}, y: 0.5}}, to: {{x: 0.2, y: 0.5}}, duration: {duration}}}\n"
    )
    return load_scenario(path)


@pytest.mark.parametrize(
    "duration,x",
    [
        ("0ms", "0.8"),
        ("1201ms", "0.8"),
        ("81.5ms", "0.8"),
        ("300ms", "1"),
        ("300ms", "0.2"),
        ("300ms", "true"),
    ],
)
def test_invalid_swipe(tmp_path, duration, x):
    with pytest.raises(InvalidDocument):
        sample(tmp_path / "test.yaml", duration, x)


def test_replay_swipe(tmp_path):
    path = tmp_path / "test.yaml"
    save_scenario(sample(path, "0.3s"), path)
    action, error = resolve_step(load_scenario(path).steps[0], Observation(step=1))
    assert not error
    device = DeviceInfo(serial="example", platform="ios", screen_width=390, screen_height=844)
    client = Mock()
    ReinClient.act(client, device, action, [])
    client._post_json.assert_called_once_with(
        "/devices/example/swipe",
        {"fromX": 312, "fromY": 422, "toX": 78, "toY": 422, "durationMs": 300},
        params=client._after_params(),
    )
    with pytest.raises(ReinError):
        ReinClient.act(client, device.model_copy(update={"screen_width": 0}), action, [])
    assert client._post_json.call_count == 1


def test_recovery_is_private_and_conditional(tmp_path):
    project = tmp_path / "work"
    store = Recordings(StudioSettings(project, project / "scenarios", project / "runs"))
    store.directory = tmp_path / "drafts"
    name = "scenarios/main.yaml"
    action = ReviewItem(key=str(uuid4()), at=0, x=4, y=5, reason="unknown")
    draft = Checkpoint(
        path=name, revision="", key=str(uuid4()), pending=[action], source="steps: []", version=1
    )
    create = RecordingWrite(path=name, previous=None, draft=draft)
    store.write(create)
    assert not project.exists()
    assert store.read(name) == draft
    assert not store.location(name).stat().st_mode & 0o077
    with pytest.raises(Problem):
        store.write(create)
    with pytest.raises(Problem):
        store.read("../main.yaml")
    store.write(RecordingWrite(path=name, previous=draft.key, draft=None))
    assert store.read(name) is None


def test_swipe_round_trip_from_replay_trace(tmp_path):
    import json

    import httpx

    from autocruise.execution.replay import Replayer
    from autocruise.scenarios.compiler import compile_document

    traces = []
    sent = []

    def handle(request):
        assert request.url.path == "/devices/test/swipe"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"value": {}})

    class Driver(ReinClient):
        def observe(self, device, step):
            return Observation(step=step, screen_width=360, screen_height=800)

    device = DeviceInfo(serial="test", platform="android", screen_width=360, screen_height=800)
    case = sample(tmp_path / "test.yaml")
    with Driver(transport=httpx.MockTransport(handle), post_action_delay=0) as client:
        result = Replayer().replay_scenario(case, device, client, on_step=traces.append)
    assert result.succeeded
    assert sent == [{"fromX": 288, "fromY": 400, "toX": 72, "toY": 400, "durationMs": 300}]
    assert compile_document(traces, name="Replay").steps[0].swipe == case.steps[0].swipe
