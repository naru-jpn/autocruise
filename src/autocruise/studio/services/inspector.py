"""Read-only Inspector snapshots. Keep pixels and element geometry together."""

from base64 import b64encode
from contextlib import contextmanager
from dataclasses import dataclass
from time import time
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from autocruise.core.models import DeviceInfo, Element, Observation
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.targeting import Context, Evidence
from autocruise.tools.runtime import is_managed

from ..errors import Problem
from ..state import StudioSettings
from .documents import Documents
from .leases import DeviceLeases


class Capture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grant: str = ""
    serial: str = Field(min_length=1)
    detailed: bool = False
    resolution: Literal["logical", "native"] = "logical"


class LocatorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selected: int
    elements: list[Element]

    def selection(self) -> Element:
        lookup = {el.index: el for el in self.elements}
        if len(lookup) != len(self.elements) or self.selected not in lookup:
            raise Problem(422, "invalid_request", "Select an element from a single screen.")
        return lookup[self.selected]


class ElementMetadata(BaseModel):
    drawing_order: int | None = None
    window_layer: int | None = None


class Screen(BaseModel):
    metadata: list[ElementMetadata] | None = None
    fresh: bool = False
    id: str
    captured_at: float
    source: Literal["device", "session"]
    device: DeviceInfo
    elements: list[Element]
    media_type: Literal["image/jpeg", "image/png", "image/webp"]
    image: str


@dataclass(frozen=True)
class Snapshot:
    device: DeviceInfo
    observation: Observation
    captured_at: float

    def evidence(self, key: str, owner: str) -> Evidence:
        device = self.device
        context = Context(device.serial, owner, key, device.screen_width, device.screen_height)
        return Evidence.capture(self.observation, context)

    def screen(self, source: Literal["device", "session"], key: str) -> Screen:
        obs = self.observation
        if not obs.screenshot_bytes or obs.image_media_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise Problem(502, "device_unavailable", "No supported image was returned. Refresh the screen.")
        metadata = None
        if obs.hierarchy is not None:
            metadata = []
            for path in obs.hierarchy.paths:
                node = obs.hierarchy.nodes[path]
                metadata.append(
                    ElementMetadata(
                        drawing_order=node.drawing_order,
                        window_layer=node.window.layer if node.window else None,
                    )
                )
        return Screen(
            metadata=metadata,
            fresh=obs.fresh,
            id=key,
            captured_at=self.captured_at,
            source=source,
            device=self.device,
            elements=obs.elements,
            media_type=obs.image_media_type,
            image=b64encode(obs.screenshot_bytes).decode("ascii"),
        )


class Inspector:
    def __init__(self, settings: StudioSettings, leases: DeviceLeases):
        self.settings = settings
        self.leases = leases
        self.library = None
        if settings.demo:
            from autocruise.demo.library import Library

            self.library = Library()

    @contextmanager
    def client(self, timeout=5):
        try:
            if self.library:
                yield self.library
                return
            with ReinClient(
                base_url=self.settings.rein_url, token=self.settings.rein_token, timeout=timeout
            ) as client:
                yield client
        except ReinError as exc:
            # Only map known setup hints. Other rein failures may contain device identifiers.
            setup = "no matching iOS agent; run rein setup ios"
            if exc.message in (setup, setup + " --team <TEAM_ID>"):
                command = "rein setup ios"
                managed = is_managed("rein", self.settings.rein_url)
                if managed:
                    command = "autocruise " + command
                if exc.message != setup:
                    command += " --team ABCDE12345 (replace ABCDE12345 with your Apple team ID)"
                raise Problem(
                    409 if managed else 502,
                    "ios_setup_required" if managed else "device_unavailable",
                    f"iOS agent not ready. Run {command}, then retry.",
                ) from exc
            if exc.code == "startup":
                raise Problem(502, "device_unavailable", exc.message) from exc
            if exc.code == "not_found":
                raise Problem(404, "not_found", "Device disconnected. Find devices again.") from exc
            raise Problem(
                502, "device_unavailable", "Unlock the device and run autocruise doctor. Check your rein server or run autocruise setup --device."
            ) from exc

    def devices(self) -> list[DeviceInfo]:
        with self.client() as client:
            return client.list_devices()

    def capture(self, request: Capture, authorize) -> tuple[Screen, Evidence]:
        # Resolve by exact serial. Never fall back to another attached device.
        try:
            with self.leases.preview(request.serial) as validate, self.client(timeout=190) as client:
                viewer = authorize()
                if self.settings.demo:
                    client = viewer.library
                device = client.resolve_device(request.serial)
                if (device.serial, device.platform) != (request.serial, viewer.grant.platform):
                    raise HTTPException(409)
                authorize()
                # XCTest defaults to SpringBoard when the app was opened outside rein.
                # Never launch or activate an app from a read-only preview.
                app = Documents(self.settings).config().app if device.platform == "ios" else None
                scoped = app and client.inspect_foreground(device.serial, app)
                capture = client.observe_for_review if request.detailed else client.observe
                observation = capture(device, 1, annotate=False, logical=request.resolution == "logical")
                if scoped and not client.inspect_foreground(device.serial, app):
                    raise Problem(409, "device_unavailable", "The foreground app changed. Refresh the screen.")
                snapshot = Snapshot(device, observation, time())
                screen = snapshot.screen("device", uuid4().hex)
                validate()
        except HTTPException as exc:
            raise Problem(409, "device_busy", "Device in use. Refresh after execution finishes.") from exc
        return screen, snapshot.evidence(screen.id, request.grant)
