"""Authenticated, one-way H.264 preview delivery for the local Workbench."""

import secrets
import struct
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import TYPE_CHECKING, Literal

import anyio
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from autocruise.core.models import DeviceInfo
from autocruise.devices.capture import CaptureError, StreamEnded, VideoConfiguration
from autocruise.targeting import Evidence, Point, Resolution, resolve_target

from ..errors import Problem
from ..services.capture import Grant
from ..services.inspector import Capture, Screen
from . import controls

if TYPE_CHECKING:
    from autocruise.demo.library import Library

MEDIA = "application/vnd.autocruise.preview.v1"
MAX_RECORD = 8 * 1024 * 1024 + 33
HEARTBEAT = 1.0
WRITE_TIMEOUT = 2.0
RESTART_TIMEOUT = 4.0
# A torn-down USB connection may surface as EOF before a device notification.
SOURCE_LOSS = {
    "device_disconnected",
    "capture_failed",
    "helper_exited",
    "capture_stopped",
    "scrcpy_connection_lost",
    "scrcpy_stream_ended",
}


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["device", "execution"]
    target: str = Field(min_length=1, max_length=512)
    live: bool = False


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grant: str = Field(min_length=32, max_length=64)


class PreviewRequest(Ticket):
    preview_id: str | None = Field(default=None, min_length=32, max_length=64)


class StopPreview(Ticket):
    release: bool = False
    preview_id: str = Field(min_length=32, max_length=64)


@dataclass
class Viewer:
    grant: Grant
    device: DeviceInfo
    expires: float
    streaming: bool = False
    preview_id: str | None = None
    stopped: bool = False
    release_source: bool = False
    restart: anyio.Event | None = None
    library: "Library | None" = None
    frames: controls.Frames = field(default_factory=controls.Frames)
    # Allow a click racing the next preview. Never retain images or element text.
    evidence: deque[Evidence] = field(default_factory=lambda: deque(maxlen=2), repr=False)


class TargetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grant: str | None = None
    session: str | None = None
    snapshot: str = Field(min_length=1, max_length=512)
    point: Point


def expired():
    return Problem(409, "device_busy", "Preview expired. Select the device again.")


def record(event, epoch, generation):
    if event is None:
        body = b"\x03"
    elif isinstance(event, StreamEnded):
        body = b"\x04\x02" if event.reason == "revoked" else b"\x04\x01"
    elif isinstance(event, VideoConfiguration):
        body = (
            struct.pack(">BQ16sII", 0, epoch, generation.bytes, event.width, event.height)
            + event.initialization
        )
    else:
        body = struct.pack(">Bq", 1 if event.keyframe else 2, event.pts_us) + event.payload
    if len(body) > MAX_RECORD:
        raise CaptureError("Oversized video record")
    return struct.pack(">I", len(body)) + body


class ObservationResponse(Response):
    media_type = "application/json"

    def __init__(self, screen, coordinator, viewer):
        super().__init__(screen.model_dump_json())
        self.coordinator = coordinator
        self.viewer = viewer

    async def __call__(self, scope, receive, send):
        grant = self.viewer.grant
        try:
            with self.coordinator.leases.delivery(grant.serial, grant.epoch):
                self.coordinator.validate(grant)
                if self.viewer.expires <= monotonic():
                    raise expired()
                with anyio.fail_after(WRITE_TIMEOUT):
                    await super().__call__(scope, receive, send)
        except HTTPException as exc:
            raise expired() from exc


class Preview(Response):
    media_type = MEDIA

    def __init__(self, coordinator, viewer, release, inputs=None):
        self.inputs = inputs
        super().__init__(headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
        del self.headers["content-length"]
        self.coordinator = coordinator
        self.viewer = viewer
        self.release = release

    async def __call__(self, scope, receive, send):
        stack = ExitStack()
        grant = self.viewer.grant
        try:
            try:
                reader = await anyio.to_thread.run_sync(
                    stack.enter_context,
                    self.coordinator.view(
                        grant, self.viewer.device, stop_requested=lambda: self.viewer.release_source
                    ),
                )
                self.coordinator.validate(grant)
            except HTTPException as exc:
                raise expired() from exc
            except (CaptureError, OSError) as exc:
                if str(exc) == "Give the selected iOS device a unique name":
                    raise Problem(
                        409, "duplicate_device_name", "Rename one of the connected iPhones and retry Live."
                    ) from exc
                raise Problem(502, "device_unavailable", "Live preview unavailable. Use Snapshot.") from exc

            async with anyio.create_task_group() as group:

                async def watch():
                    while (await receive())["type"] != "http.disconnect":
                        pass
                    group.cancel_scope.cancel()

                group.start_soon(watch)
                try:
                    with anyio.fail_after(WRITE_TIMEOUT):
                        await send(
                            {"type": "http.response.start", "status": 200, "headers": self.raw_headers}
                        )
                    while not self.viewer.stopped:
                        try:
                            event = await anyio.to_thread.run_sync(reader.read, HEARTBEAT)
                        except TimeoutError:
                            event = None
                        try:
                            if isinstance(event, StreamEnded) and event.reason in SOURCE_LOSS:
                                await anyio.to_thread.run_sync(self.coordinator.source_lost, grant)
                            with self.coordinator.leases.condition:
                                if self.inputs and isinstance(event, (StreamEnded, VideoConfiguration)):
                                    self.inputs.release(self.viewer)
                                self.viewer.frames.observe(reader.generation.hex, event)
                            data = record(event, grant.epoch, reader.generation)
                            end = isinstance(event, StreamEnded)
                            with self.coordinator.leases.delivery(grant.serial, grant.epoch):
                                self.coordinator.validate(grant)
                                if self.viewer.expires <= monotonic():
                                    raise expired()
                                await self.write(send, data, end)
                        except (HTTPException, Problem):
                            await self.write(send, record(StreamEnded("revoked"), 0, None), True)
                            break
                        except (CaptureError, struct.error):
                            await self.write(send, record(StreamEnded("invalid"), 0, None), True)
                            break
                        if end:
                            break
                    else:
                        await self.write(send, b"", True)
                except (TimeoutError, OSError):
                    # No further writes to a stalled transport.
                    pass
                finally:
                    group.cancel_scope.cancel()
        finally:
            with self.coordinator.leases.condition:
                self.viewer.frames = controls.Frames()
                if self.inputs:
                    self.inputs.release(self.viewer)
            with anyio.CancelScope(shield=True):
                try:
                    await anyio.to_thread.run_sync(stack.close)
                finally:
                    self.release()

    @staticmethod
    async def write(send, data, end):
        with anyio.fail_after(WRITE_TIMEOUT):
            await send({"type": "http.response.body", "body": data, "more_body": not end})


def register(router, inspector, sessions):
    coordinator = sessions.capture
    viewers: dict[str, Viewer] = {}
    lock = coordinator.leases.condition
    inputs = controls.Controls(coordinator, inspector)

    def lookup(key):
        with lock:
            viewer = viewers.get(key)
            if not viewer or viewer.expires <= monotonic():
                raise expired()
        try:
            coordinator.validate(viewer.grant)
        except HTTPException as exc:
            raise expired() from exc
        return viewer

    controls.register(router, inputs, lookup)

    @router.post("/selections")
    def select_target(request: Selection) -> Ticket:
        try:
            if request.kind == "device":
                before = coordinator.leases.epoch(request.target)
                # A cold XCUITest launch can take up to three minutes in rein.
                with inspector.client(timeout=190) as client:
                    if request.live and not inspector.settings.demo:
                        for candidate in client.list_devices():
                            if candidate.serial == request.target:
                                coordinator.prepare_preview(candidate, inspector.settings.rein_url, before)
                                break
                    device = client.resolve_device(request.target)
                if device.serial != request.target:
                    raise expired()
                grant = coordinator.select(device, inspector.settings.rein_url)
                if grant.epoch != before:
                    raise expired()
            else:
                item = sessions.get(request.target)
                if item.identity["evidence_suppressed"] or not item.latest.serial:
                    raise expired()
                grant = coordinator.select(item.device, inspector.settings.rein_url, execution=request.target)
                device = item.device
        except HTTPException as exc:
            raise expired() from exc
        key = secrets.token_urlsafe(32)
        with lock:
            now = monotonic()
            for old, value in list(viewers.items()):
                if value.expires <= now and not value.streaming:
                    del viewers[old]
            if len(viewers) >= 128:
                raise expired()
            viewer = Viewer(grant, device, now + 15)
            if inspector.settings.demo:
                from autocruise.demo.library import Library

                viewer.library = Library()
            viewers[key] = viewer
        return Ticket(grant=key)

    @router.post("/selections/status", status_code=204)
    def status(ticket: Ticket):
        viewer = lookup(ticket.grant)
        with lock:
            if viewer.expires <= monotonic():
                raise expired()
            viewer.expires = monotonic() + 15

    @router.post("/selections/release", status_code=204)
    def release_target(ticket: Ticket):
        with lock:
            viewer = viewers.pop(ticket.grant, None)
            if viewer:
                inputs.release(viewer)
                viewer.expires = 0
        if viewer:
            coordinator.disconnect(viewer.grant)

    @router.post("/observations", response_model=Screen)
    def capture(request: Capture) -> Response:
        viewer = lookup(request.grant)
        if viewer.grant.execution or request.serial != viewer.grant.serial:
            raise expired()
        screen, evidence = inspector.capture(request, lambda: lookup(request.grant))
        lookup(request.grant)
        with lock:
            viewer.evidence.append(evidence)
        return ObservationResponse(screen, coordinator, viewer)

    @router.post("/targets")
    def target(request: TargetRequest) -> Resolution:
        """Resolve against the exact frozen observation. Never query the device."""
        if request.session and not request.grant:
            owner = request.session
            item = sessions.get(owner)
            number = item.latest.observation
            key = f"{owner}-{number}"
            if request.snapshot != key or item.identity["evidence_suppressed"]:
                return Resolution(status="stale", reasons=("context_changed",))
            try:
                evidence = item.observation(number).evidence(key, owner)
            except Problem as exc:
                if exc.status != 404:
                    raise
                return Resolution(status="stale", reasons=("context_changed",))
        elif request.grant and not request.session:
            owner = request.grant
            viewer = lookup(owner)
            with lock:
                evidence = next((e for e in viewer.evidence if e.context.snapshot == request.snapshot), None)
            if not evidence:
                return Resolution(status="stale", reasons=("context_changed",))
        else:
            raise Problem(422, "invalid_request", "Select one snapshot source.")
        context = replace(evidence.context, session=owner, snapshot=request.snapshot)
        return resolve_target(evidence, request.point, context)

    @router.post("/previews/stop", status_code=204)
    def stop_preview(ticket: StopPreview):
        # A fetch abort may leave the HTTP stream open. A delayed stop must
        # never affect a newer preview using the same device selection.
        with lock:
            viewer = viewers.get(ticket.grant)
            if viewer and viewer.preview_id == ticket.preview_id:
                viewer.stopped = True
                viewer.release_source = ticket.release
                inputs.release(viewer)

    @router.post(
        "/previews",
        response_class=Response,
        responses={200: {"content": {MEDIA: {"schema": {"type": "string", "format": "binary"}}}}},
    )
    async def preview(ticket: PreviewRequest, request: Request):
        # A browser abort returns before the previous reader has closed its USB
        # transport. Allow one successor per selection, without blocking the
        # event loop or keeping the admission lock during cleanup.
        viewer = lookup(ticket.grant)
        with lock:
            if viewer.restart is not None:
                raise expired()
            pending = viewer.restart = anyio.Event() if viewer.streaming else None

        try:
            if pending is not None:
                with anyio.move_on_after(RESTART_TIMEOUT):
                    await pending.wait()
                if not pending.is_set() or await request.is_disconnected():
                    raise expired()
            with lock:
                if lookup(ticket.grant) is not viewer or viewer.streaming:
                    raise expired()
                viewer.streaming = True
                viewer.preview_id = ticket.preview_id
                viewer.stopped = False
                viewer.release_source = False
        finally:
            with lock:
                viewer.restart = None

        def release():
            with lock:
                viewer.streaming = False
                viewer.preview_id = None
                if viewer.restart is not None:
                    viewer.restart.set()

        if viewer.library is not None:
            from .demo import library_preview

            return library_preview(viewer, inputs, lambda: lookup(ticket.grant), release, ticket.grant)
        return Preview(coordinator, viewer, release, inputs)
