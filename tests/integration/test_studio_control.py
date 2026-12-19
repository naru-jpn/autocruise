"""Exercise admission independently of hardware, including Run handoff."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from autocruise.core.models import DeviceInfo
from autocruise.devices.capture import StreamEnded, VideoConfiguration, VideoPacket
from autocruise.devices.rein import ReinError
from autocruise.studio.api.controls import Begin, Command, Controls, Display
from autocruise.studio.api.previews import Viewer
from autocruise.studio.errors import Problem
from autocruise.studio.services.capture import CaptureCoordinator
from autocruise.studio.services.leases import DeviceLeases

STREAM = "a" * 32
DEVICE = DeviceInfo(serial="test", platform="ios", screen_width=390, screen_height=844)
FRAME = Display(stream=STREAM, config=1, packet=1, width=780, height=1688)
TAP = {"kind": "tap", "start": {"x": 0.1, "y": 0.5}}
BEGIN = Begin(grant="x" * 32, frame=FRAME)


def viewer(coordinator):
    grant = coordinator.select(DEVICE, "http://localhost")
    v = Viewer(grant, DEVICE, monotonic() + 15, streaming=True)
    v.frames.observe(STREAM, VideoConfiguration(780, 1688, b"config"))
    v.frames.observe(STREAM, VideoPacket(1, b"data", True))
    return v


@pytest.fixture
def active():
    coordinator = CaptureCoordinator(DeviceLeases())
    rein = Mock()
    rein.resolve_device.return_value = DEVICE
    inspector = SimpleNamespace(
        settings=SimpleNamespace(rein_url="http://localhost"), client=lambda timeout: nullcontext(rein)
    )
    controls = Controls(coordinator, inspector)
    v = viewer(coordinator)
    token = controls.begin(v, BEGIN)
    cmd = Command(control=token.control, frame=FRAME.model_copy(), sequence=1, gesture=TAP)
    return controls, v, cmd, rein


def test_exclusive_and_ordered(active):
    controls, v, cmd, rein = active
    other = viewer(controls.coordinator)
    with pytest.raises(Problem):
        controls.begin(other, BEGIN)
    controls.send(cmd)
    rein.send_gesture.assert_called_once_with("test", (39, 422), None, 0)
    v.frames.observe(STREAM, None)
    for bad in (cmd, cmd.model_copy(update={"sequence": 2})):
        with pytest.raises(Problem):
            controls.send(bad)
    assert rein.send_gesture.call_count == 1
    v.frames.observe(STREAM, VideoPacket(2, b"next"))
    controls.send(
        Command(
            control=cmd.control,
            frame=FRAME.model_copy(update={"packet": 2}),
            sequence=2,
            gesture={
                "kind": "wheel",
                "start": {"x": 0.1, "y": 0.5},
                "end": {"x": 0.1, "y": 0.25},
                "duration": 300,
            },
        )
    )
    rein.send_gesture.assert_called_with("test", (39, 422), (39, 211), 300)
    rein.resolve_device.assert_called_once_with("test")
    controls.release(v)
    controls.begin(other, BEGIN)
    with pytest.raises(Problem):
        controls.send(cmd)


@pytest.mark.parametrize(
    "change",
    ["release", "lost", "rotation", "stale", "revoked", "stop", "owner", "expiry", "edge", "size", "other"],
)
def test_invalidated_before_send(active, change):
    c, v, cmd, rein = active
    if change == "release":
        c.release(v)
    elif change == "lost":
        v.frames.observe(STREAM, StreamEnded("capture_failed"))
    elif change == "rotation":
        v.frames.observe(STREAM, VideoConfiguration(1688, 780, b"config"))
    elif change == "stale":
        v.frames.recent[0] = (1, monotonic() - 2)
    elif change == "revoked":
        v.grant.revoked.set()
    elif change == "stop":
        v.streaming = False
    elif change == "owner":
        c.leases.invalidate("test")
    elif change == "expiry":
        v.expires = monotonic()
    elif change == "edge":
        cmd.gesture.start.x = 0.99999
    elif change == "size":
        cmd.frame.width = 781
    elif change == "other":
        cmd.frame.stream = "b" * 32
    with pytest.raises(Problem):
        c.send(cmd)
    rein.send_gesture.assert_not_called()


def test_uncertain_requires_review(active):
    c, v, cmd, rein = active
    rein.send_gesture.side_effect = TimeoutError
    with pytest.raises(Problem, match="unknown"):
        c.send(cmd)
    with pytest.raises(Problem):
        c.send(cmd)
    with pytest.raises(HTTPException), c.leases.hold("test", execution=True):
        pytest.fail()
    with pytest.raises(Problem, match="unknown"):
        c.begin(v, BEGIN)
    c.begin(v, BEGIN.model_copy(update={"reviewed": True}))
    assert rein.send_gesture.call_count == 1


@pytest.mark.parametrize("fail", [False, True])
def test_run_waits_for_admitted_input(active, fail):
    c, _, cmd, rein = active
    started, finish, taken = Event(), Event(), Event()

    def send(*args):
        started.set()
        assert finish.wait(3)
        if fail:
            raise TimeoutError

    def run():
        with c.leases.reserve("test", execution=True):
            taken.set()
            c.leases.drain("test")

    rein.send_gesture.side_effect = send
    with ThreadPoolExecutor(2) as pool:
        manual = pool.submit(c.send, cmd)
        assert started.wait(1)
        with pytest.raises(Problem):
            c.send(cmd)
        execution = pool.submit(run)
        assert taken.wait(1) and not execution.done()
        with pytest.raises(Problem):
            c.send(cmd)
        finish.set()
        if fail:
            with pytest.raises(Problem):
                manual.result()
            with pytest.raises(HTTPException):
                execution.result()
        else:
            manual.result()
            execution.result()
    assert rein.send_gesture.call_count == 1


@pytest.mark.parametrize("value", [-1, 1, float("nan"), "0.2", True])
def test_invalid_positions(value):
    with pytest.raises(ValueError):
        Command(
            control="x" * 32, sequence=1, frame=FRAME, gesture={"kind": "tap", "start": {"x": value, "y": 0}}
        )


@pytest.mark.parametrize("change", ["serial", "platform", "rotation", "unavailable", "handoff", "frame"])
def test_ios_rechecks_connection_before_grant(active, change):
    controls, v, _, rein = active
    controls.release(v)

    def refresh(serial):
        if change == "unavailable":
            raise ReinError("private-device", code="not_found")
        if change == "handoff":
            controls.leases.invalidate(serial)
        if change == "frame":
            v.frames.observe(STREAM, VideoConfiguration(780, 1688, b"changed"))
        updates = {
            "serial": {"serial": "other"},
            "platform": {"platform": "android"},
            "rotation": {"screen_width": 844, "screen_height": 390},
        }
        return DEVICE.model_copy(update=updates.get(change, {}))

    rein.resolve_device.side_effect = refresh
    with pytest.raises(Problem):
        controls.begin(v, BEGIN)
    assert not controls.owners and not controls.leases.previews
    rein.send_gesture.assert_not_called()


def test_recording_writes_before_input_and_rejects_stale_writer(active, tmp_path):
    from uuid import uuid4

    from autocruise.studio.services.recordings import Checkpoint, Recordings, RecordingWrite, ReviewItem
    from autocruise.studio.state import StudioSettings

    controls, viewer, command, rein = active
    store = controls.recordings = Recordings(
        StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs")
    )
    store.directory = tmp_path / "checkpoints"
    name = "scenarios/test.yaml"
    item = ReviewItem(key=str(uuid4()), at=0, x=39, y=422, reason="unknown")
    checkpoint = Checkpoint(
        key=str(uuid4()), version=1, path=name, revision="", source="steps: []", pending=[item]
    )
    write = RecordingWrite(path=name, previous=None, draft=checkpoint)
    command = command.model_copy(update={"recording": write})
    observed = []
    rein.send_gesture.side_effect = lambda *_: observed.append(store.read(name))
    controls.send(command)
    assert observed == [checkpoint]
    assert store.unsaved() == [name]
    viewer.frames.observe(STREAM, VideoPacket(2, b"new"))
    with pytest.raises(Problem) as error:
        controls.send(
            command.model_copy(update={"sequence": 2, "frame": FRAME.model_copy(update={"packet": 2})})
        )
    assert error.value.status == 409
    assert rein.send_gesture.call_count == 1
    assert not controls.leases.inputs


@pytest.mark.parametrize("change", ["same", "lost", "stale", "handoff", "rotation"])
def test_idle_ios_input_rechecks_before_dispatch(active, change):
    controls, v, cmd, rein = active
    controls.owners[DEVICE.serial].checked -= 10

    def probe(serial):
        if change == "lost":
            raise ReinError("disconnected", code="not_found")
        if change == "stale":
            v.frames.recent.clear()
        if change == "handoff":
            controls.release(v)
        if change == "rotation":
            return DEVICE.model_copy(update={"screen_width": 844})
        return DEVICE

    rein.resolve_device.side_effect = probe
    if change == "same":
        controls.send(cmd)
        rein.send_gesture.assert_called_once()
    else:
        with pytest.raises(Problem) as error:
            controls.send(cmd)
        assert error.value.detail.code in ("control_expired", "stale_frame")
        rein.send_gesture.assert_not_called()
    assert rein.resolve_device.call_count == 2
    assert not controls.leases.inputs and not controls.leases.uncertain
