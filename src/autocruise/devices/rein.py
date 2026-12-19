"""HTTP client for `rein serve` with iOS / Android platform abstraction."""

from __future__ import annotations

import base64
import time
from typing import Any, Self

import httpx

from autocruise.core.interaction import tap_position
from autocruise.core.models import (
    Action,
    ActionOutcome,
    DeviceInfo,
    Element,
    Frame,
    Observation,
)
from autocruise.devices.audio import AudioSource
from autocruise.devices.hierarchy import parse_hierarchy


class ReinError(RuntimeError):
    """Error returned by `rein serve`."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "error",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _parse_elements(raw_elements: list[dict[str, Any]]) -> list[Element]:
    elements: list[Element] = []
    for idx, raw in enumerate(raw_elements):
        raw_frame = raw.get("frame")
        frame = Frame.model_validate(raw_frame) if isinstance(raw_frame, dict) else None
        elements.append(
            Element(
                index=idx,
                parent_index=raw.get("parent_index") if type(raw.get("parent_index")) is int else None,
                role=str(raw.get("role", "")),
                type=str(raw.get("type", "")),
                text=str(raw.get("text", "")),
                id=str(raw.get("id", "")),
                selector=str(raw.get("selector", "")),
                frame=frame,
                disabled=bool(raw.get("disabled", False)),
                selected=bool(raw.get("selected", False)),
                focused=bool(raw.get("focused", False)),
                checked=bool(raw.get("checked", False)),
            )
        )
    return elements


class ReinClient:
    """Thin HTTP client for `rein serve` (`http://127.0.0.1:7200`).

    Absorbs iOS / Android differences (e.g., screen dimensions for swipe,
    optional `app` query param on iOS, `back` fallback on iOS when unsupported,
    and `type-into` vs tap+`type`).
    """

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:7200",
        *,
        token: str | None = None,
        timeout: float = 30.0,
        app: str | None = None,
        grid: bool | int = False,
        wait_after: bool = False,
        post_action_delay: float = 0.35,
        quiet_ms: int | None = 500,
        ignore: list[str] | None = None,
        audio: AudioSource | None = None,
        autostart: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if autostart and transport is None:
            from autocruise.tools.runtime import ServiceError, ensure

            try:
                ensure("rein", base_url, token)
            except ServiceError as exc:
                raise ReinError(str(exc), code="startup") from exc
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._base_url = base_url.rstrip("/")
        self._app = app
        self._grid = grid
        self._wait_after = wait_after
        self._post_action_delay = post_action_delay
        self._quiet_ms = quiet_ms
        self._ignore = list(ignore) if ignore else []
        self._audio = audio
        self._client = httpx.Client(
            base_url=self._base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def bind_audio(self, source: AudioSource | None) -> None:
        """Borrow an already prepared source on the replay thread. The caller owns teardown."""
        self._audio = source

    def close(self) -> None:
        self._client.close()

    def _raise_for_error(self, resp: httpx.Response) -> None:
        if resp.is_success:
            return
        code = "http_error"
        message = resp.text or f"HTTP {resp.status_code}"
        try:
            payload = resp.json()
            err = payload.get("error")
            if isinstance(err, dict):
                code = str(err.get("code", code))
                message = str(err.get("message", message))
        except ValueError:
            pass
        raise ReinError(message, status_code=resp.status_code, code=code)

    def _get_json(self, path: str, params: list[tuple[str, str]] | None = None) -> dict[str, Any]:
        try:
            resp = self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ReinError(f"transport error: {exc}", code="transport_error") from exc
        self._raise_for_error(resp)
        return resp.json()

    def _post_json(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        params: list[tuple[str, str]] | None = None,
    ) -> dict[str, Any]:
        try:
            resp = self._client.post(path, json=body, params=params)
        except httpx.HTTPError as exc:
            raise ReinError(f"transport error: {exc}", code="transport_error") from exc
        self._raise_for_error(resp)
        return resp.json()

    def _after_params(self) -> list[tuple[str, str]] | None:
        if not self._wait_after:
            return None
        params: list[tuple[str, str]] = [("after", "elements")]
        if self._quiet_ms is not None:
            params.append(("quietMs", str(self._quiet_ms)))
        for sel in self._ignore:
            params.append(("ignore", sel))
        return params

    def _finish_action(self, res: dict[str, Any]) -> ActionOutcome | None:
        if self._wait_after:
            return self._extract_outcome(res)
        if self._post_action_delay > 0:
            time.sleep(self._post_action_delay)
        return None

    def list_devices(self) -> list[DeviceInfo]:
        data = self._get_json("/devices")
        raw_devices = data.get("value") or []
        return [
            DeviceInfo(
                serial=str(d.get("serial", "")),
                platform=str(d.get("platform", "")).lower(),
                kind=str(d.get("kind", "")),
                state=str(d.get("state", "")),
                model=str(d.get("model", "")),
            )
            for d in raw_devices
        ]

    def get_info(self, serial: str) -> dict[str, Any]:
        data = self._get_json(f"/devices/{serial}/info")
        val = data.get("value")
        return val if isinstance(val, dict) else {}

    def activate_app(self, serial: str, app_id: str) -> None:
        """Bring `app_id` to foreground on the device (launching if needed)."""
        self._post_json(f"/devices/{serial}/apps/{app_id}/activate")

    def resolve_device(self, serial: str | None = None) -> DeviceInfo:
        """Select target device and enrich with screen dimensions from `/info`."""
        devices = self.list_devices()
        if not devices:
            raise ReinError("No devices connected to rein serve", code="not_found")

        chosen: DeviceInfo | None = None
        if serial is not None:
            for d in devices:
                if d.serial == serial:
                    chosen = d
                    break
            if chosen is None:
                raise ReinError(f"Device {serial!r} not found", status_code=404, code="not_found")
        else:
            ready = [d for d in devices if d.state.lower() in ("device", "booted", "connected", "ready", "")]
            pool = ready or devices
            if len(pool) > 1:
                serials = ", ".join(d.serial for d in pool)
                raise ReinError(
                    f"Multiple devices connected ({serials}); specify --serial",
                    code="ambiguous_device",
                )
            chosen = pool[0]

        try:
            info = self.get_info(chosen.serial)
        except ReinError as exc:
            # CoreMediaIO USB audio capture can momentarily re-enumerate usbmux;
            # rein serve drops the stale handle on error, so one retry reconnects cleanly.
            if "usbmux:" not in exc.message:
                raise
            time.sleep(0.5)
            info = self.get_info(chosen.serial)
        screen = info.get("screen") or {}
        platform = str(info.get("platform") or chosen.platform).lower()
        return chosen.model_copy(
            update={
                "platform": platform,
                "model": str(info.get("model") or chosen.model),
                "screen_width": float(screen.get("width", 0.0)),
                "screen_height": float(screen.get("height", 0.0)),
                "screen_scale": float(screen.get("scale", 1.0)),
            }
        )

    def features(self, serial: str) -> frozenset[str]:
        """Read capabilities for this connection. Reconnecting can replace the agent."""
        try:
            status = self._get_json(f"/devices/{serial}/status").get("value")
        except ReinError as exc:
            if exc.status_code in (404, 501):
                return frozenset()
            raise
        if not isinstance(status, dict) or status.get("ready") is not True:
            raise ReinError("Invalid agent status", code="invalid_status")
        features = status.get("features", [])
        if not isinstance(features, list) or any(not isinstance(f, str) for f in features):
            raise ReinError("Invalid agent capabilities", code="invalid_status")
        return frozenset(features)

    def _read(self, serial: str, route: str, params: list[tuple[str, str]], fresh: bool):
        if fresh:
            params.append(("fresh", "1"))
        data = self._get_json(f"/devices/{serial}/{route}", params=params or None)
        if fresh and data.get("fresh") is not True:
            raise ReinError("Cache reset was not confirmed", code="unconfirmed_freshness")
        return data.get("value")

    def get_elements(self, serial: str, *, platform: str = "", fresh: bool = False) -> list[Element]:
        params: list[tuple[str, str]] = []
        if self._app and platform == "ios":
            params.append(("app", self._app))
        return _parse_elements(self._read(serial, "elements", params, fresh) or [])

    def get_screenshot(
        self,
        serial: str,
        *,
        platform: str = "",
        annotate: bool = True,
        logical: bool = True,
        fmt: str = "jpeg",
        quality: int = 75,
    ) -> bytes:
        params: list[tuple[str, str]] = [
            ("format", fmt),
            ("quality", str(quality)),
        ]
        if annotate:
            params.append(("annotate", "1"))
        if logical:
            params.append(("logical", "1"))
        if self._app and platform == "ios":
            params.append(("app", self._app))
        try:
            resp = self._client.get(f"/devices/{serial}/screenshot", params=params)
        except httpx.HTTPError as exc:
            raise ReinError(f"transport error: {exc}", code="transport_error") from exc
        self._raise_for_error(resp)
        return resp.content

    def observe_for_review(
        self, device: DeviceInfo, step: int, *, annotate: bool = True, logical: bool = True
    ) -> Observation:
        """One detailed read for inspection or recovery. Never retry a failed reset as ordinary."""
        return self.observe(
            device,
            step,
            annotate=annotate,
            logical=logical,
            hierarchy=True,
            fresh="freshTree" in self.features(device.serial),
        )

    def observe(
        self,
        device: DeviceInfo,
        step: int,
        *,
        annotate: bool = True,
        logical: bool = True,
        grid: bool | int | None = None,
        fmt: str = "jpeg",
        quality: int = 75,
        hierarchy: bool = False,
        fresh: bool = False,
    ) -> Observation:
        """Pair a tree-derived summary with the subsequent screenshot in one request."""
        params: list[tuple[str, str]] = [
            ("format", fmt),
            ("quality", str(quality)),
        ]
        if annotate:
            params.append(("annotate", "1"))
        if logical:
            params.append(("logical", "1"))
        effective_grid = self._grid if grid is None else grid
        if isinstance(effective_grid, bool):
            if effective_grid:
                params.append(("grid", "1"))
        elif effective_grid > 0:
            params.append(("grid", str(effective_grid)))
        if self._app and device.platform == "ios":
            params.append(("app", self._app))

        if hierarchy:
            params.append(("include", "hierarchy"))
        try:
            val = self._read(device.serial, "observe", params.copy(), fresh) or {}
        except ReinError as exc:
            # Tearing down a USB preview can drop the agent connection midway
            # through a snapshot. Fetch a whole new observation, never an input.
            if device.platform != "ios" or exc.code != "internal" or not (
                "usbmux:" in exc.message
                or (exc.message.startswith("agent: GET /") and ': Get "http://agent/' in exc.message)
            ):
                raise
            time.sleep(0.5)
            val = self._read(device.serial, "observe", params, fresh) or {}
        try:
            elements = _parse_elements(val.get("elements") or [])
            structure = None
            if hierarchy:
                for element in elements:
                    element.parent_index = None
                structure = parse_hierarchy(val, elements)
        except (ValueError, TypeError, AttributeError, OverflowError):
            raise ReinError(
                "Invalid observation mapping", code="invalid_hierarchy" if hierarchy else "invalid_elements"
            ) from None
        screenshot_b64 = val.get("screenshot") or ""
        screenshot = base64.b64decode(screenshot_b64) if screenshot_b64 else b""
        media_type = str(val.get("mediaType") or f"image/{fmt}")
        current_app = str(val.get("currentApp") or "")

        audio_snap = self._audio.snapshot() if self._audio is not None else None

        return Observation(
            step=step,
            elements=elements,
            hierarchy=structure,
            fresh=fresh,
            screenshot_bytes=screenshot,
            image_media_type=media_type,
            platform=device.platform,
            current_app=current_app,
            screen_width=device.screen_width,
            screen_height=device.screen_height,
            audio=audio_snap.metrics if audio_snap is not None else None,
            audio_pcm_bytes=audio_snap.pcm_bytes if audio_snap is not None else b"",
        )

    def send_gesture(
        self, serial: str, start: tuple[int, int], end: tuple[int, int] | None, duration_ms: int
    ) -> None:
        """Send a validated manual gesture once, without waiting for UI stability."""
        x, y = start
        if end is None:
            self._post_json(f"/devices/{serial}/tap", {"x": x, "y": y})
        else:
            self._post_json(
                f"/devices/{serial}/swipe",
                {"fromX": x, "fromY": y, "toX": end[0], "toY": end[1], "durationMs": duration_ms},
            )

    def act(
        self,
        device: DeviceInfo,
        action: Action,
        elements: list[Element],
    ) -> ActionOutcome | None:
        """Execute a normalized action on the device and wait for UI stability.

        Returns an `ActionOutcome` populated from `after` when `?after=elements`
        is returned by `rein serve`.
        """
        serial = device.serial
        params = self._after_params()

        if action.kind in ("done", "escalate"):
            return None

        if action.kind == "tap":
            if action.target is None or not (0 <= action.target < len(elements)):
                raise ReinError(
                    f"Invalid tap target index: {action.target} (len={len(elements)})",
                    code="bad_request",
                )
            el = elements[action.target]
            if action.at is not None:
                try:
                    x, y = tap_position(el, action.at, device.screen_width, device.screen_height)
                except ValueError as exc:
                    raise ReinError(str(exc), code="invalid_tap_position") from exc
                if el.index != action.target or (action.x, action.y) not in ((None, None), (x, y)):
                    raise ReinError("The resolved tap position changed.", code="stale_target")
                res = self._post_json(f"/devices/{serial}/tap", {"x": x, "y": y}, params=params)
                return self._finish_action(res)
            # Prefer frame center from the already-captured observation to avoid
            # an extra UI-tree lookup (+300ms on iOS) and volatile timer selectors.
            if el.frame is not None:
                cx, cy = el.frame.center
                res = self._post_json(
                    f"/devices/{serial}/tap",
                    {"x": round(cx), "y": round(cy)},
                    params=params,
                )
                return self._finish_action(res)
            if el.selector:
                res = self._post_json(
                    f"/devices/{serial}/tap",
                    {"selector": el.selector},
                    params=params,
                )
                return self._finish_action(res)
            raise ReinError(
                f"Element [{el.index}] has neither selector nor frame",
                code="bad_request",
            )

        if action.kind == "tap_xy":
            if action.x is None or action.y is None:
                raise ReinError(
                    "tap_xy action requires both x and y coordinates",
                    code="bad_request",
                )
            res = self._post_json(
                f"/devices/{serial}/tap",
                {"x": round(action.x), "y": round(action.y)},
                params=params,
            )
            return self._finish_action(res)

        if action.kind == "swipe":
            gesture = action.swipe
            w, h = device.screen_width, device.screen_height
            if not gesture or not (w > 0 and h > 0):
                raise ReinError("Missing swipe geometry", code="bad_request")
            x, y = round(w * gesture.start.x), round(h * gesture.start.y)
            u, v = round(w * gesture.end.x), round(h * gesture.end.y)
            if (x, y) == (u, v) or max(x, u) >= w or max(y, v) >= h:
                raise ReinError("Invalid swipe after rounding", code="bad_request")
            return self._finish_action(
                self._post_json(
                    f"/devices/{serial}/swipe",
                    {"fromX": x, "fromY": y, "toX": u, "toY": v, "durationMs": gesture.duration_ms},
                    params=params,
                )
            )

        if action.kind in ("scroll_down", "scroll_up"):
            w = device.screen_width if device.screen_width > 0 else 400.0
            h = device.screen_height if device.screen_height > 0 else 800.0
            cx = round(w * 0.5)
            if action.kind == "scroll_down":
                from_y, to_y = round(h * 0.75), round(h * 0.25)
            else:
                from_y, to_y = round(h * 0.25), round(h * 0.75)
            res = self._post_json(
                f"/devices/{serial}/swipe",
                {
                    "fromX": cx,
                    "fromY": from_y,
                    "toX": cx,
                    "toY": to_y,
                    "durationMs": 300,
                },
                params=params,
            )
            return self._finish_action(res)

        if action.kind == "back":
            try:
                res = self._post_json(f"/devices/{serial}/key", {"key": "back"}, params=params)
                return self._finish_action(res)
            except ReinError as exc:
                # Fallback for iOS configurations where `key back` is unsupported
                if device.platform == "ios" and exc.code == "unsupported":
                    w = device.screen_width if device.screen_width > 0 else 400.0
                    h = device.screen_height if device.screen_height > 0 else 800.0
                    res = self._post_json(
                        f"/devices/{serial}/swipe",
                        {
                            "fromX": max(5, round(w * 0.02)),
                            "fromY": round(h * 0.5),
                            "toX": round(w * 0.8),
                            "toY": round(h * 0.5),
                            "durationMs": 300,
                        },
                        params=params,
                    )
                    return self._finish_action(res)
                raise

        if action.kind == "type":
            if action.text is None:
                raise ReinError("type action requires text", code="bad_request")
            if action.target is not None:
                if not (0 <= action.target < len(elements)):
                    raise ReinError(
                        f"Invalid type target index: {action.target}",
                        code="bad_request",
                    )
                el = elements[action.target]
                if el.selector:
                    res = self._post_json(
                        f"/devices/{serial}/type-into",
                        {"selector": el.selector, "text": action.text},
                        params=params,
                    )
                    return self._finish_action(res)
                if not el.frame:
                    raise ReinError(
                        "Cannot target this input without a selector or frame", code="bad_request"
                    )
                if el.frame is not None:
                    cx, cy = el.frame.center
                    self._post_json(f"/devices/{serial}/tap", {"x": round(cx), "y": round(cy)})
            res = self._post_json(
                f"/devices/{serial}/type",
                {"text": action.text},
                params=params,
            )
            return self._finish_action(res)

        raise ReinError(f"Unsupported action kind: {action.kind}", code="bad_request")

    @staticmethod
    def _extract_outcome(res: dict[str, Any]) -> ActionOutcome | None:
        after = res.get("after")
        if not isinstance(after, dict):
            return None
        raw_elements = after.get("elements")
        elements = _parse_elements(raw_elements) if isinstance(raw_elements, list) else None
        raw_changed = after.get("changed")
        changed = bool(raw_changed) if isinstance(raw_changed, bool) else None
        raw_stable = after.get("stable")
        stable = bool(raw_stable) if isinstance(raw_stable, bool) else None
        return ActionOutcome(
            stable=stable,
            changed=changed,
            current_app=str(after.get("currentApp") or ""),
            elements=elements,
        )

    def relaunch_app(self, serial: str, app: str) -> None:
        """Require both calls to succeed before executing scenario steps."""
        self._post_json(f"/devices/{serial}/apps/{app}/terminate")
        self.activate_app(serial, app)

    def open_url(self, serial: str, url: str) -> None:
        """Open a deep link or URL on the target device."""
        self._post_json(f"/devices/{serial}/open-url", {"url": url})
