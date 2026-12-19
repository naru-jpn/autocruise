"""Exercise Studio admission, native lifetime and replay binding without a phone."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from autocruise.core.models import DeviceInfo
from autocruise.devices.capture import (
    AudioChunk,
    CaptureError,
    CapturePlan,
    StreamEnded,
    VideoConfiguration,
    VideoPacket,
)
from autocruise.execution.control import ExecutionCancelled, ExecutionControl
from autocruise.execution.interruptions import ReadinessError
from autocruise.scenarios.models import Scenario, ScenarioStep
from autocruise.scenarios.spec import Expect
from autocruise.studio.services.capture import CaptureCoordinator, audio_route
from autocruise.studio.services.leases import DeviceLeases

URL = "http://127.0.0.1:7200"
PHONE = DeviceInfo(platform="ios", serial="phone", kind="device")
PIXEL = DeviceInfo(platform="android", serial="pixel", kind="device")
VIDEO = CapturePlan(video=True)
AUDIO = CapturePlan(audio=True)
BOTH = CapturePlan(video=True, audio=True)
EMPTY = Scenario(name="test")
CHECK = Scenario(
    name="verify",
    steps=[
        ScenarioStep(
            action="assert",
            condition=Expect.model_validate({"all": [{"any": [{"audio": {"active": True}}]}]}),
        )
    ],
)


class Native:
    def __init__(self):
        self.log = []
        self.live = set()
        self.entered = Event()
        self.allow = Event()
        self.allow.set()
        self.reject = None

    @contextmanager
    def prepare(self, device, plan):
        serial = device.serial
        assert serial not in self.live
        self.log.append((serial, plan))
        if self.reject == plan:
            raise CaptureError("unsupported")
        self.live.add(serial)
        try:
            if device == PHONE:
                self.entered.set()
                assert self.allow.wait(3)
            yield self
        finally:
            self.live.remove(serial)
            self.log.append((serial, "close"))

    @contextmanager
    def video(self, emit):
        self.publish = emit
        emit(VideoConfiguration(720, 1520, b"config"))
        emit(VideoPacket(0, b"idr", True))
        yield

    @contextmanager
    def audio(self, emit):
        emit(AudioChunk(0, bytes(640)))
        yield


@pytest.fixture
def studio():
    leases = DeviceLeases()
    manager = CaptureCoordinator(leases, playback=True)
    native = Native()
    manager.providers = dict.fromkeys(["ios", "android"], native)
    yield manager, native
    manager.close()
    assert not native.live and not leases.serials


def run(
    manager,
    scenario=EMPTY,
    *,
    sensitive=False,
    source=None,
    execution="run",
    check=lambda: None,
    device=PHONE,
    rein=None,
):
    cfg = SimpleNamespace(audio_source=source, rein_url=URL)
    runner = SimpleNamespace(connection=cfg, project=cfg)
    if rein is None:
        rein = Mock()
        rein.resolve_device.return_value = device
    return manager.binding(runner, scenario, sensitive=sensitive, execution=execution, check=check)(
        rein, device
    )


def test_handoff_reuses_scope_revokes_both_tabs_and_never_restores_old_grant(studio):
    m, n = studio
    first = m.select(PHONE, URL)
    second = m.select(PHONE, URL)
    with m.view(first, PHONE) as a, m.view(second, PHONE) as b:
        assert n.log == [("phone", VIDEO)]
        with run(m) as audio:
            assert audio is None
            assert isinstance(a.read(0), StreamEnded) and isinstance(b.read(0), StreamEnded)
            with pytest.raises(HTTPException):
                m.select(PHONE, URL)
            with pytest.raises(HTTPException):
                m.select(PHONE, URL, execution="other")
            attached = m.select(PHONE, URL, execution="run")
            with m.view(attached, PHONE) as v:
                assert isinstance(v.read(0), VideoConfiguration)
            assert n.log == [("phone", VIDEO)]
        assert not n.live
        for grant in [first, second, attached]:
            with pytest.raises(HTTPException):
                m.validate(grant)


def test_audio_replans_before_run_and_outlives_readers(studio):
    m, n = studio
    with m.view(m.select(PHONE, URL), PHONE), run(m, CHECK) as audio:
        assert n.log == [("phone", VIDEO), ("phone", "close"), ("phone", BOTH)]
        with m.view(m.select(PHONE, URL, execution="run"), PHONE):
            pass
        assert audio.snapshot().pcm_bytes == bytes(640)
    assert not n.live
    with pytest.raises(CaptureError):
        audio.snapshot()


def test_disconnect_and_idle_reuse(studio):
    m, n = studio
    a, b = m.select(PHONE, URL), m.select(PHONE, URL)
    with m.view(a, PHONE) as first, m.view(b, PHONE) as second:
        m.disconnect(a)
        n.publish(VideoPacket(1, b"next", True))
        assert isinstance(first.read(0), StreamEnded)
        assert isinstance(second.read(0), VideoConfiguration)
        with pytest.raises(HTTPException):
            m.validate(a)
    assert n.live
    with m.view(b, PHONE):
        assert len(n.log) == 1
    m.disconnect(b)
    assert not n.live


@pytest.mark.parametrize("sensitive,execution", [(True, "run"), (False, None)])
def test_private_or_legacy_execution_blocks_all_delivery(studio, sensitive, execution):
    m, n = studio
    with m.view(m.select(PHONE, URL), PHONE) as old, run(m, sensitive=sensitive, execution=execution):
        assert not n.live
        assert isinstance(old.read(0), StreamEnded)
        with pytest.raises(HTTPException):
            m.select(PHONE, URL, execution="run")
        with pytest.raises(HTTPException), m.leases.preview("phone"):
            pytest.fail()


def test_no_media_by_default_no_late_replan(studio):
    m, n = studio
    with run(m):
        with pytest.raises(HTTPException):
            m.select(PHONE, URL, execution="run")
        with pytest.raises(HTTPException), m.exclusive("phone"):
            pytest.fail()
        with run(m, device=PIXEL, execution="second"):
            assert not n.log
    assert not n.log


def test_busy_read_drains_before_admission(studio):
    m, n = studio

    def execute():
        with run(m, CHECK):
            return True

    with ThreadPoolExecutor() as pool:
        with m.leases.preview("phone") as validate:
            future = pool.submit(execute)
            with m.leases.condition:
                assert m.leases.condition.wait_for(lambda: "phone" in m.leases.serials, timeout=2)
            assert not n.log
            with pytest.raises(HTTPException):
                validate()
            with pytest.raises(HTTPException), m.leases.preview("phone"):
                pytest.fail()
        assert future.result(timeout=2)


def test_cancellation_during_prepare_reserves_only_that_serial(studio):
    m, n = studio
    control = ExecutionControl()
    n.allow.clear()

    def execute():
        with run(m, CHECK, check=control.check):
            pytest.fail()

    with ThreadPoolExecutor() as pool:
        future = pool.submit(execute)
        try:
            assert n.entered.wait(2)
            control.stop()
            with pytest.raises(HTTPException), run(m):
                pytest.fail()
            with m.view(m.select(PIXEL, URL), PIXEL):
                assert n.live == {"phone", "pixel"}
        finally:
            n.allow.set()
        with pytest.raises(ExecutionCancelled):
            future.result(timeout=2)
    assert not n.live


def test_pending_preview_cannot_publish_after_reservation(studio):
    m, n = studio
    n.allow.clear()
    grant = m.select(PHONE, URL)

    def preview():
        with m.view(grant, PHONE):
            pytest.fail()

    def execute():
        with run(m, sensitive=True):
            assert not n.live

    with ThreadPoolExecutor() as pool:
        read = pool.submit(preview)
        assert n.entered.wait(2)
        job = pool.submit(execute)
        with m.leases.condition:
            assert m.leases.condition.wait_for(lambda: "phone" in m.leases.serials, timeout=2)
        n.allow.set()
        with pytest.raises(HTTPException):
            read.result(timeout=2)
        job.result(timeout=2)


def test_audio_survives_optional_preview_failure(studio):
    m, n = studio
    n.reject = BOTH
    with m.view(m.select(PHONE, URL), PHONE), run(m, CHECK) as audio:
        assert n.log[-1] == ("phone", AUDIO)
        assert audio.snapshot().pcm_bytes
        with pytest.raises(HTTPException):
            m.select(PHONE, URL, execution="run")


@pytest.mark.parametrize("close", ["reset_previews", "close"])
def test_project_or_shutdown_invalidates_tabs(studio, close):
    m, n = studio
    old = m.select(PHONE, URL)
    with m.view(old, PHONE) as view:
        getattr(m, close)()
        assert not n.live and isinstance(view.read(0), StreamEnded)
        with pytest.raises(HTTPException):
            m.validate(old)


def test_route_and_target_checks(studio):
    m, n = studio
    with pytest.raises(ReadinessError):
        audio_route(CHECK, None, sensitive=False, playback=False)
    assert not audio_route(EMPTY, "ios", sensitive=True, playback=True).native
    assert audio_route(CHECK, "file:source.wav", sensitive=False, playback=True).external
    with pytest.raises(CaptureError), m.view(m.select(PHONE, "https://remote.invalid"), PHONE):
        pytest.fail()
    assert not n.log
    rein = Mock()
    rein.resolve_device.return_value = PIXEL
    with pytest.raises(CaptureError), run(m, CHECK, rein=rein):
        pytest.fail()
    assert not n.live


def test_runner_borrows_external_audio_only_after_reservation(studio, monkeypatch, tmp_path):
    from contextlib import nullcontext

    from autocruise.execution import runner
    from autocruise.studio.services import capture

    m, n = studio
    rein = Mock()
    rein.resolve_device.return_value = PHONE
    monkeypatch.setattr(runner, "ReinClient", lambda **kwargs: nullcontext(rein))
    monkeypatch.setattr(runner, "open_audio_source", lambda *_: pytest.fail("duplicate source"))
    events = []
    source = Mock()
    source.snapshot.return_value.pcm_bytes = b"\0\0"

    @contextmanager
    def external(spec):
        assert spec == "file:input.wav"
        assert rein.resolve_device.called and "phone" in m.leases.serials
        events.append("open")
        try:
            yield source
        finally:
            assert "phone" in m.leases.serials
            rein.bind_audio.assert_called_with(None)
            events.append("close")

    monkeypatch.setattr(capture, "open_audio_source", external)
    engine = runner.Runner.from_project(tmp_path, runner.Connection(audio_source="file:input.wav"))
    binding = m.binding(engine, CHECK, sensitive=False, execution="run")
    with engine.replay_session(binding=binding) as session:
        assert session.device == PHONE and events == ["open"]
        rein.bind_audio.assert_called_once_with(source)
        with pytest.raises(HTTPException), engine.replay_session(binding=binding):
            pytest.fail()
    assert events == ["open", "close"] and not n.log


def test_legacy_action_revokes_preview_and_blocks_run(studio):
    m, n = studio
    grant = m.select(PHONE, URL)
    with m.view(grant, PHONE) as reader, m.exclusive(PHONE.serial):
        assert not n.live and isinstance(reader.read(0), StreamEnded)
        with pytest.raises(HTTPException), run(m):
            pytest.fail()
    with pytest.raises(HTTPException):
        m.validate(grant)


def test_private_audio_requires_explicit_check_and_forbids_clips(studio):
    m, n = studio
    with run(m, sensitive=True, source="ios") as audio:
        assert audio is None and not n.live
    clip = Scenario(
        name="private",
        steps=[
            ScenarioStep(
                action="assert",
                condition=Expect.model_validate({"audio": {"active": True, "save_clip": True}}),
            )
        ],
    )
    with pytest.raises(ReadinessError), run(m, clip, sensitive=True):
        pytest.fail()
    with run(m, CHECK, sensitive=True) as audio:
        assert audio.snapshot().pcm_bytes
        assert n.log == [("phone", AUDIO)]


def test_ended_audio_prevents_dispatch(studio, monkeypatch):
    m, n = studio

    @contextmanager
    def ended(emit):
        emit(StreamEnded("lost"))
        yield

    monkeypatch.setattr(n, "audio", ended)
    with pytest.raises(CaptureError, match="lost"), run(m, CHECK):
        pytest.fail()
    assert not n.live
    with run(m):
        pass


def test_loss_during_rein_readiness_never_reaches_worker(studio, monkeypatch):
    m, n = studio
    rein = Mock()

    @contextmanager
    def audio(emit):
        def recheck(serial):
            emit(StreamEnded("capture_lost"))
            return PHONE

        rein.resolve_device.side_effect = recheck
        emit(AudioChunk(0, bytes(640)))
        yield

    monkeypatch.setattr(n, "audio", audio)
    with pytest.raises(CaptureError, match="capture_lost"), run(m, CHECK, rein=rein):
        pytest.fail()
    assert not n.live


def test_idle_timer_cannot_close_a_reopened_preview(studio, monkeypatch):
    from autocruise.studio.services import capture

    m, n = studio
    callbacks = []

    def timer(interval, callback):
        assert interval == 5
        callbacks.append(callback)
        return Mock()

    monkeypatch.setattr(capture, "Timer", timer)
    grant = m.select(PHONE, URL)
    with m.view(grant, PHONE):
        pass
    with m.view(grant, PHONE) as view:
        callbacks[0]()
        assert isinstance(view.read(0), VideoConfiguration)
    callbacks[1]()
    assert not n.live and len(n.log) == 2


def test_lost_source_skips_idle_reuse_and_preserves_other_devices(studio):
    manager, native = studio
    old = manager.select(PHONE, URL)
    peer = manager.select(PHONE, URL)
    other = manager.select(PIXEL, URL)
    with manager.view(old, PHONE), manager.view(peer, PHONE) as second, manager.view(other, PIXEL):
        manager.source_lost(old)
        assert native.live == {PIXEL.serial}
        assert isinstance(second.read(timeout=0), StreamEnded)
        with pytest.raises(HTTPException):
            manager.validate(peer)
        manager.validate(other)
        fresh = manager.select(PHONE, URL)
        with manager.view(fresh, PHONE):
            manager.source_lost(peer)
            manager.validate(fresh)
            assert native.live == {PHONE.serial, PIXEL.serial}


def test_loss_report_from_previous_viewer_cannot_end_execution_audio(studio):
    manager, native = studio
    preview = manager.select(PHONE, URL)
    with manager.view(preview, PHONE), run(manager, CHECK) as audio:
        attached = manager.select(PHONE, URL, execution="run")
        manager.source_lost(preview)
        manager.source_lost(attached)
        manager.validate(attached)
        assert native.live == {PHONE.serial}
        assert audio.snapshot().pcm_bytes


def test_run_claim_survives_browser_release_before_device_resolution(studio):
    manager, native = studio
    grant = manager.select(PHONE, URL)
    with manager.view(grant, PHONE):
        finish = manager.retain_preview(PHONE.serial, "run")
        manager.disconnect(grant)
        with pytest.raises(HTTPException):
            manager.validate(grant)
    try:
        with run(manager):
            assert native.log == [("phone", VIDEO)]
            manager.select(PHONE, URL, execution="run")
    finally:
        finish()
    assert not native.live


def test_cancel_before_device_resolution_releases_retained_transport(studio):
    manager, native = studio
    grant = manager.select(PHONE, URL)
    with manager.view(grant, PHONE):
        finish = manager.retain_preview(PHONE.serial, "cancelled")
    manager.disconnect(grant)
    assert native.live
    finish()
    assert not native.live


def test_explicit_stop_skips_idle_window_without_revoking_selection(studio):
    manager, native = studio
    grant = manager.select(PHONE, URL)
    with manager.view(grant, PHONE, stop_requested=lambda: True):
        assert native.live
    assert not native.live
    manager.validate(grant)


def test_auto_live_prepares_without_publishing_or_reopening(studio):
    manager, native = studio
    epoch = manager.leases.epoch(PHONE.serial)
    manager.prepare_preview(PHONE, URL, epoch)
    assert native.live and not hasattr(native, "publish")
    grant = manager.select(PHONE, URL)
    with manager.view(grant, PHONE, stop_requested=lambda: True):
        assert len(native.log) == 1
    assert not native.live


def test_auto_live_is_optional_and_respects_epoch(studio):
    manager, native = studio
    epoch = manager.leases.epoch(PHONE.serial)
    manager.prepare_preview(PHONE, URL, epoch + 1)
    assert not native.log
    native.reject = CapturePlan(video=True)
    manager.prepare_preview(PHONE, URL, epoch)
    assert not native.live
    manager.validate(manager.select(PHONE, URL))
