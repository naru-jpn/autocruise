"""Studio media ownership. No HTTP transport or UI state lives here."""

import logging
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock, Timer
from urllib.parse import urlsplit

from fastapi import HTTPException

from autocruise.core.models import DeviceInfo
from autocruise.devices.audio import AudioSource, open_audio_source
from autocruise.devices.capture import (
    AndroidCaptureProvider,
    CaptureError,
    CapturePlan,
    CaptureProvider,
    CaptureSession,
    IosCaptureProvider,
    VideoStream,
    open_capture,
)
from autocruise.devices.rein import ReinClient
from autocruise.execution.interruptions import ReadinessError
from autocruise.execution.runner import MediaBinding, Runner
from autocruise.scenarios.models import Scenario
from autocruise.scenarios.spec import Condition, ExpectStep

from .leases import DeviceLeases


@dataclass(frozen=True)
class AudioRoute:
    native: bool = False
    external: str | None = None
    ios_filter: str | None = None


def _audio_required(condition: Condition | None) -> bool:
    return bool(
        condition
        and (condition.audio or any(_audio_required(child) for child in condition.all or condition.any or []))
    )


def audio_route(scenario: Scenario, spec: str | None, *, sensitive: bool, playback: bool) -> AudioRoute:
    """Inspect expanded flows, composite assertions and interruption handlers."""
    conditions = [s.condition for s in scenario.steps if s.condition]
    for handler in scenario.active_handlers:
        conditions.append(handler.when)
        conditions.extend(s.expect for s in handler.steps or [] if isinstance(s, ExpectStep))
    required = any(map(_audio_required, conditions)) or any(
        check and check.audio_check for step in scenario.steps for check in (step.guard, step.expect)
    )
    if sensitive:
        if any(s.wants_audio_clip for s in scenario.steps) or any(c.save_clip for c in conditions):
            raise ReadinessError("audio.private", "Secret scenarios cannot save audio clips.")
        if not required:
            return AudioRoute()
    source = (spec or "").strip()
    if source == "ios" or source.startswith("ios:"):
        return AudioRoute(native=True, ios_filter=source[4:] or "")
    if source:
        return AudioRoute(external=source)
    if required and not playback:
        raise ReadinessError(
            "audio.missing", "Configure an audio source or enable device playback for Studio."
        )
    return AudioRoute(native=required)


@dataclass(frozen=True)
class Grant:
    """Internal capability. Never construct this from client-provided fields."""

    serial: str
    epoch: int
    endpoint: str
    platform: str
    execution: str | None = None
    revoked: Event = field(default_factory=Event, repr=False)


@dataclass
class _Slot:
    # Serialize native transitions only for this device. Never hold the
    # admission condition across blocking calls or the lifetime of a reader.
    transition: Lock = field(default_factory=Lock)
    scope: ExitStack = field(default_factory=ExitStack)
    session: CaptureSession | None = None
    plan: CapturePlan | None = None
    target: tuple[str, str] | None = None
    pending: str | None = None
    owner: str | None = None
    readers: dict[VideoStream, Grant] = field(default_factory=dict)
    timer: Timer | None = None

    def cancel_timer(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def detach(self):
        self.cancel_timer()
        readers, self.readers = self.readers, {}
        with ExitStack() as cleanup:
            for reader in readers:
                cleanup.callback(reader.close)

    def release(self):
        self.pending = None
        self.owner = None
        self.session = None
        self.plan = None
        self.target = None
        try:
            self.detach()
        finally:
            self.scope.close()


class CaptureCoordinator:
    def __init__(
        self,
        leases: DeviceLeases,
        *,
        server: Path | None = None,
        playback: bool = False,
        idle_seconds: float = 5,
    ):
        self.leases = leases
        self.playback = playback
        self.idle_seconds = idle_seconds
        self.providers: dict[str, CaptureProvider] = {"ios": IosCaptureProvider(keep_discovery=True)}
        if server:
            self.providers["android"] = AndroidCaptureProvider(server)
        self._slots: dict[str, _Slot] = {}

    def _slot(self, serial: str) -> _Slot:
        with self.leases.condition:
            if self.leases.closed:
                raise HTTPException(409, "Studio is closing.")
            return self._slots.setdefault(serial, _Slot())

    def prepare_preview(self, device: DeviceInfo, endpoint: str, epoch: int):
        """Switch USB modes before starting XCUITest. No reader or control grant yet."""
        if device.platform != "ios" or device.kind != "device":
            return
        slot = self._slot(device.serial)
        with slot.transition:
            if slot.session or slot.owner or slot.pending or self.leases.epoch(device.serial) != epoch:
                return
            try:
                self._prepare(slot, device, endpoint, CapturePlan(video=True))
            except (CaptureError, OSError):
                # Selection can still use snapshots. The viewer reports Live errors.
                return
            # Allow one CoreDevice rediscovery and a cold Agent launch.
            self._idle(slot, device.platform, preparing=True)

    def retain_preview(self, serial: str | None, execution: str) -> Callable[[], None]:
        """Pin only the transport while Run resolves its device, never a control grant."""
        if not serial:
            return lambda: None
        slot = self._slot(serial)
        with slot.transition:
            if not slot.readers or slot.owner or slot.pending or not slot.target or slot.target[1] != "ios":
                return lambda: None
            slot.pending = execution
            slot.cancel_timer()

        def finish():
            with slot.transition:
                if slot.pending == execution:
                    slot.pending = None
                    if not slot.readers and slot.owner is None:
                        slot.release()

        return finish

    def _prepare(
        self, slot: _Slot, device: DeviceInfo, endpoint: str, plan: CapturePlan, ios_filter: str | None = None
    ) -> CaptureSession:
        target = (endpoint, device.platform)
        provider = self.providers.get(device.platform)
        if (
            not provider
            or device.kind not in ("", "device")
            or urlsplit(endpoint).hostname not in {"127.0.0.1", "::1", "localhost"}
        ):
            raise CaptureError("Native capture requires a supported local USB device")
        if slot.session and slot.target == target and slot.plan == plan:
            return slot.session
        slot.release()
        if ios_filter:
            provider = IosCaptureProvider(device_filter=ios_filter)
        slot.session = slot.scope.enter_context(open_capture(device, provider, plan))
        slot.plan = plan
        slot.target = target
        return slot.session

    def select(self, device: DeviceInfo, endpoint: str, *, execution: str | None = None) -> Grant:
        """Issue a grant only after the caller resolves the device and authorizes the viewer."""
        slot = self._slot(device.serial)
        with slot.transition:
            epoch = self.leases.epoch(device.serial, execution=execution is not None)
            if execution is not None and (slot.owner != execution or not slot.plan or not slot.plan.video):
                raise HTTPException(409, "Follow execution observations.")
            if slot.target and slot.target != (endpoint, device.platform):
                raise HTTPException(409, "Capture target changed.")
            return Grant(device.serial, epoch, endpoint, device.platform, execution)

    def validate(self, grant: Grant):
        if (
            grant.revoked.is_set()
            or self.leases.epoch(grant.serial, execution=grant.execution is not None) != grant.epoch
        ):
            raise HTTPException(409, "Preview expired.")

    @contextmanager
    def view(
        self, grant: Grant, device: DeviceInfo, *, stop_requested: Callable[[], bool] = lambda: False
    ) -> Iterator[VideoStream]:
        """Each tab borrows one reader. Only a standalone viewer may create a scope."""
        if (device.serial, device.platform) != (grant.serial, grant.platform):
            raise HTTPException(409, "Capture target changed.")
        slot = self._slot(grant.serial)
        with slot.transition:
            self.validate(grant)
            if slot.owner != grant.execution or (
                slot.target and slot.target != (grant.endpoint, grant.platform)
            ):
                raise HTTPException(409, "Preview expired.")
            slot.cancel_timer()
            try:
                session = slot.session
                if grant.execution is None:
                    session = self._prepare(slot, device, grant.endpoint, CapturePlan(video=True))
                if session is None:
                    raise HTTPException(409, "Preview unavailable.")
                reader = session.video()
                try:
                    self.validate(grant)
                except BaseException:
                    reader.close()
                    raise
                slot.readers[reader] = grant
            except BaseException:
                if not slot.readers and slot.owner is None and slot.pending is None:
                    slot.release()
                raise
        try:
            yield reader
        finally:
            with slot.transition:
                if reader in slot.readers:
                    del slot.readers[reader]
                    try:
                        reader.close()
                    finally:
                        if not slot.readers and slot.owner is None and slot.pending is None:
                            if stop_requested():
                                slot.release()
                            else:
                                self._idle(slot, device.platform)

    def _idle(self, slot: _Slot, platform: str, *, preparing: bool = False):
        if platform != "ios" or self.idle_seconds <= 0:
            slot.release()
            return

        def expire():
            with slot.transition:
                if slot.timer is timer:
                    slot.release()

        timer = slot.timer = Timer(12 if preparing else self.idle_seconds, expire)
        timer.daemon = True
        timer.start()

    def source_lost(self, grant: Grant):
        """A disconnected standalone source must not survive in the iOS reuse window."""
        if grant.execution is not None:
            return
        slot = self._slot(grant.serial)
        with slot.transition:
            with self.leases.condition:
                if not self.leases.is_current(grant.serial, grant.epoch) or grant.revoked.is_set():
                    return
                self.leases.invalidate(grant.serial)
            slot.release()

    def disconnect(self, grant: Grant):
        """Revoke only this tab. Bypass grace when it was the last interest."""
        slot = self._slot(grant.serial)
        with slot.transition:
            grant.revoked.set()
            for reader, owner in list(slot.readers.items()):
                if owner is grant:
                    del slot.readers[reader]
                    reader.close()
            if (
                not slot.readers
                and slot.owner is None
                and slot.pending is None
                and grant.execution is None
                and self.leases.is_current(grant.serial, grant.epoch)
            ):
                slot.release()

    @contextmanager
    def exclusive(self, serial):
        """Legacy one-shot commands cannot run alongside a standalone preview."""
        slot = self._slot(serial)
        with self.leases.hold(serial):
            with slot.transition:
                slot.release()
            yield

    def _plan(
        self, slot: _Slot, device: DeviceInfo, endpoint: str, video: bool, route: AudioRoute
    ) -> CaptureSession | None:
        if not video and not route.native:
            slot.release()
            return None
        try:
            return self._prepare(
                slot, device, endpoint, CapturePlan(video=video, audio=route.native), route.ios_filter
            )
        except CaptureError:
            # An optional preview may fall back to observations. Never discard required audio.
            if not route.native:
                slot.release()
                return None
            if not video:
                raise
            return self._prepare(slot, device, endpoint, CapturePlan(audio=True), route.ios_filter)

    @contextmanager
    def _audio(self, route: AudioRoute, session: CaptureSession | None) -> Iterator[AudioSource | None]:
        if route.native:
            assert session is not None
            with session.audio() as audio:
                audio.wait_ready(timeout=5)
                yield audio
        elif route.external:
            external = open_audio_source(route.external)
            if external is None:
                raise CaptureError("Audio unavailable")
            with external as audio:
                if not audio.snapshot().pcm_bytes:
                    raise CaptureError("Audio unavailable")
                yield audio
        else:
            yield None

    def binding(
        self,
        runner: Runner,
        scenario: Scenario,
        *,
        sensitive: bool,
        execution: str | None = None,
        check: Callable[[], None] = lambda: None,
    ) -> MediaBinding:
        route = audio_route(
            scenario,
            runner.connection.audio_source or runner.project.audio_source,
            sensitive=sensitive,
            playback=self.playback,
        )
        endpoint = runner.connection.rein_url or runner.project.rein_url

        @contextmanager
        def bind(rein: ReinClient, device: DeviceInfo) -> Iterator[AudioSource | None]:
            check()
            if scenario.platform and scenario.platform != device.platform:
                raise PlatformMismatch
            if route.ios_filter is not None and device.platform != "ios":
                raise CaptureError("The selected audio route requires iOS")
            slot = self._slot(device.serial)
            with self.leases.reserve(device.serial, execution=True):
                try:
                    with slot.transition:
                        had_scope = slot.session is not None
                        video = bool(
                            execution
                            and not sensitive
                            and (slot.readers or slot.pending == execution)
                            and slot.target == (endpoint, device.platform)
                        )
                        if slot.pending == execution and execution is not None:
                            slot.pending = None
                            logging.getLogger(__name__).info("iOS preview handoff: reuse=%s", video)
                        slot.detach()
                    self.leases.drain(device.serial)
                    check()
                    with slot.transition:
                        session = self._plan(slot, device, endpoint, video, route)
                    check()
                    with self._audio(route, session) as audio:
                        check()
                        if had_scope or session is not None:
                            current = rein.resolve_device(device.serial)
                            if (current.serial, current.platform) != (device.serial, device.platform):
                                raise CaptureError("Device changed during preparation")
                        # The stream may have ended while rein re-established its USB handle.
                        if route.native and audio is not None:
                            audio.snapshot(window_ms=1)
                        check()
                        with slot.transition:
                            self.leases.epoch(device.serial, execution=True)
                            slot.owner = execution
                        yield audio
                finally:
                    with slot.transition:
                        slot.release()

        return bind

    def reset_previews(self):
        with self.leases.condition:
            slots = {}
            for serial, slot in self._slots.items():
                if serial not in self.leases.serials:
                    self.leases.invalidate(serial)
                    slots[serial] = slot
        with ExitStack() as cleanup:
            for serial, slot in slots.items():
                cleanup.callback(self._reset, serial, slot)

    def _reset(self, serial, slot):
        with slot.transition:
            with self.leases.condition:
                if serial in self.leases.serials:
                    return
            slot.release()

    def close(self):
        self.leases.close()
        try:
            self.reset_previews()
        finally:
            provider = self.providers.get("ios")
            if isinstance(provider, IosCaptureProvider):
                provider.close()


class PlatformMismatch(ValueError):
    """Reject the target before starting any capture."""
