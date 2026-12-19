"""Short-lived manual input capabilities for live, standalone preview readers."""

import math
import secrets
from collections import deque
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Literal

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from autocruise.devices.capture import StreamEnded, VideoConfiguration, VideoPacket
from autocruise.devices.rein import ReinError

from ..errors import Problem
from ..services.recordings import Recordings, RecordingWrite, Recovery

if TYPE_CHECKING:
    from .previews import Viewer

MAX_AGE = 1.5
IOS_RECHECK_AFTER = 3.0
Token = Annotated[str, Field(min_length=32, max_length=64)]
Fraction = Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]


class Position(BaseModel, strict=True, extra="forbid"):
    x: Fraction
    y: Fraction


class Tap(BaseModel, strict=True, extra="forbid"):
    kind: Literal["tap"]
    start: Position


class Swipe(BaseModel, strict=True, extra="forbid"):
    kind: Literal["swipe", "wheel"]
    start: Position
    end: Position
    duration: int = Field(ge=80, le=1200)


class Display(BaseModel, strict=True, extra="forbid"):
    stream: Token
    config: int = Field(gt=0)
    packet: int = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class Begin(BaseModel, strict=True, extra="forbid"):
    grant: Token
    frame: Display
    reviewed: bool = False


class Permission(BaseModel, strict=True, extra="forbid"):
    control: Token


class Command(Permission):
    frame: Display
    recording: RecordingWrite | None = None
    sequence: int = Field(gt=0)
    gesture: Tap | Swipe = Field(discriminator="kind")


@dataclass
class Frames:
    """Only track identities and capture arrival times. Heartbeats never authorize input."""

    stream: str = ""
    config: int = 0
    packet: int = 0
    size: tuple[int, int] = (0, 0)
    recent: deque[tuple[int, float]] = field(default_factory=lambda: deque(maxlen=120))

    def observe(self, stream, event):
        if isinstance(event, VideoConfiguration):
            self.stream = stream
            self.size = (event.width, event.height)
            self.config += 1
            self.recent.clear()
        elif isinstance(event, VideoPacket):
            self.packet += 1
            self.recent.append((self.packet, event.received_at))
        elif isinstance(event, StreamEnded):
            self.stream = ""
            self.recent.clear()

    def check(self, frame, device, after=0):
        w, h = device.screen_width, device.screen_height
        received = next((t for n, t in reversed(self.recent) if n == frame.packet), None)
        if (
            frame.stream != self.stream
            or frame.config != self.config
            or (frame.width, frame.height) != self.size
            or not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0)
            or abs(frame.width / frame.height / (w / h) - 1) > 0.02
            or received is None
            or received <= after
            or monotonic() - received > MAX_AGE
        ):
            raise Problem(409, "stale_frame", "Wait for fresh video. If the device rotated, reconnect it.")


def coordinates(point, device):
    w, h = device.screen_width, device.screen_height
    x, y = round(point.x * w), round(point.y * h)
    if not (0 <= x < w and 0 <= y < h):
        raise Problem(422, "invalid_request", "Keep the gesture inside the device screen.")
    return x, y


@dataclass
class Owner:
    key: str
    viewer: "Viewer"
    config: int
    sequence: int = 0
    after: float = 0
    checked: float = field(default_factory=monotonic)


def expired():
    return Problem(409, "control_expired", "Control ended. Check the device and enable Control again.")


def unknown():
    return Problem(409, "input_unknown", "Input outcome unknown. Check the device before continuing.")


class Controls:
    """Use the same admission lock as Run. Never hold it across driver I/O."""

    def __init__(self, coordinator, inspector):
        self.coordinator = coordinator
        self.leases = coordinator.leases
        self.inspector = inspector
        self.owners: dict[str, Owner] = {}

    def current(self, viewer):
        grant = viewer.grant
        return (
            viewer.grant.serial == viewer.device.serial
            and viewer.grant.platform == viewer.device.platform
            and viewer.streaming
            and not viewer.stopped
            and viewer.frames.stream
            and not grant.execution
            and not grant.revoked.is_set()
            and viewer.expires > monotonic()
            and self.leases.is_current(grant.serial, grant.epoch)
            and grant.serial not in self.leases.serials
            and grant.endpoint == self.inspector.settings.rein_url
        )

    def release(self, viewer):
        with self.leases.condition:
            serial = viewer.grant.serial
            owner = self.owners.get(serial)
            if owner and owner.viewer is viewer:
                del self.owners[serial]

    def check_begin(self, viewer, request):
        serial = viewer.grant.serial
        if not self.current(viewer):
            raise expired()
        viewer.frames.check(request.frame, viewer.device)
        owner = self.owners.get(serial)
        if serial in self.leases.inputs or (owner and self.current(owner.viewer)):
            raise Problem(409, "device_busy", "Device control is already in use.")
        if serial in self.leases.uncertain and not request.reviewed:
            raise unknown()

    @staticmethod
    def check_device(current, device):
        if (
            current.serial != device.serial
            or current.platform != device.platform
            or current.screen_width != device.screen_width
            or current.screen_height != device.screen_height
        ):
            raise expired()

    def begin(self, viewer, request):
        serial = viewer.grant.serial
        device = viewer.device
        if device.platform == "ios":
            # Starting USB video can invalidate rein's usbmux handle. Reconnect
            # via a read before granting control, never by retrying a gesture.
            with self.leases.condition:
                self.check_begin(viewer, request)
            try:
                # USB video can force an agent restart. Only this read may wait
                # for startup. check_begin below still rejects the old frame.
                with self.leases.preview(serial), self.inspector.client(timeout=190) as client:
                    current = client.resolve_device(serial)
            except (HTTPException, ReinError, ValueError) as exc:
                raise expired() from exc
            self.check_device(current, device)
        with self.leases.condition:
            self.check_begin(viewer, request)
            self.leases.uncertain.discard(serial)
            key = secrets.token_urlsafe(32)
            self.owners[serial] = Owner(key, viewer, viewer.frames.config)
            return Permission(control=key)

    def find(self, key):
        return next((v for v in self.owners.values() if v.key == key), None)

    def send(self, command):
        with self.inspector.client(timeout=5) as client:
            with self.leases.condition:
                owner = self.find(command.control)
                if not owner or not self.current(owner.viewer):
                    raise expired()
                viewer = owner.viewer
                device = viewer.device
                serial = device.serial
                if (
                    serial in self.leases.inputs
                    or command.sequence != owner.sequence + 1
                    or owner.config != viewer.frames.config
                ):
                    raise expired()
                viewer.frames.check(command.frame, device, owner.after)
                gesture = command.gesture
                start = coordinates(gesture.start, device)
                end, duration = None, 0
                if isinstance(gesture, Swipe):
                    end = coordinates(gesture.end, device)
                    if start == end:
                        raise Problem(422, "invalid_request", "Swipe farther across the screen.")
                    duration = gesture.duration
                self.leases.inputs.add(serial)
                owner.sequence = command.sequence
                owner.after = monotonic()
                through = viewer.frames.packet
            try:
                # Video may outlive the usbmux connection. After an idle period
                # allow only a read to reconnect, never a repeated gesture.
                if device.platform == "ios" and monotonic() - owner.checked >= IOS_RECHECK_AFTER:
                    try:
                        self.check_device(client.resolve_device(serial), device)
                    except (HTTPException, ReinError, ValueError) as exc:
                        raise expired() from exc
                    with self.leases.condition:
                        if self.find(command.control) is not owner or not self.current(viewer):
                            raise expired()
                        viewer.frames.check(command.frame, device)
                        through = viewer.frames.packet
                if command.recording is not None:
                    draft = command.recording.draft
                    if not draft or not any(item.reason == "unknown" for item in draft.pending):
                        raise Problem(422, "invalid_request", "Missing recording action.")
                    # Write ahead before crossing the driver boundary. Never replay
                    # a checkpoint on recovery, even if the connection was lost.
                    self.recordings.write(command.recording)
                    with self.leases.condition:
                        if self.find(command.control) is not owner or not self.current(viewer):
                            raise unknown()
                        try:
                            viewer.frames.check(command.frame, device)
                        except Problem as exc:
                            # The checkpoint now exists. Require explicit reconciliation.
                            raise unknown() from exc
                if viewer.library is not None:
                    client=viewer.library
                client.send_gesture(serial, start, end, duration)
                owner.checked = monotonic()
                return through
            except Problem:
                raise
            except Exception as exc:
                with self.leases.condition:
                    self.leases.uncertain.add(serial)
                    self.release(viewer)
                raise unknown() from exc
            finally:
                with self.leases.condition:
                    self.leases.inputs.remove(serial)
                    self.leases.condition.notify_all()


def register(router, controls, lookup):
    controls.recordings = Recordings(controls.inspector.settings)

    @router.get("/recordings/unsaved")
    def unsaved_recordings() -> list[str]:
        return controls.recordings.unsaved()

    @router.get("/recordings")
    def read_recording(path: str) -> Recovery:
        return Recovery(draft=controls.recordings.read(path))

    @router.put("/recordings", status_code=204)
    def write_recording(request: RecordingWrite):
        controls.recordings.write(request)

    @router.post("/controls")
    def begin(request: Begin, response: Response) -> Permission:
        viewer = lookup(request.grant)
        permission = controls.begin(viewer, request)
        response.headers["X-Control-Width"] = str(viewer.device.screen_width)
        response.headers["X-Control-Height"] = str(viewer.device.screen_height)
        return permission

    @router.post("/controls/release", status_code=204)
    def release(permission: Permission):
        with controls.leases.condition:
            if owner := controls.find(permission.control):
                controls.release(owner.viewer)

    @router.post("/controls/input", status_code=204)
    def send(command: Command, response: Response):
        # The browser may already have drawn a newer frame before this acknowledgement.
        response.headers["X-Control-Through"] = str(controls.send(command))
