"""Typed execution failures. Messages are diagnostic only."""

from pathlib import Path

import httpx

from autocruise.core.models import Category, Failure
from autocruise.devices.rein import ReinError


class StopExecution(Exception):
    def __init__(self, category: Category, code: str, message: str | None = None):
        super().__init__(message or code)
        self.category = category
        self.code = code

    def describe(self, step=None, index=None, *, recoverable=False):
        locator = step.locator if step else None
        return Failure(
            category=self.category,
            code=self.code,
            message=str(self),
            step=index + 1 if index is not None else None,
            source_file=Path(step.origin).name if step and step.origin else None,
            source_step=step.position + 1 if step and step.origin else None,
            locator=locator.model_dump(exclude_defaults=True, exclude={"frame"}) if locator else None,
            recoverable=recoverable,
        )


def device_error(exc: ReinError) -> StopExecution:
    if exc.code == "ambiguous_device":
        return StopExecution(
            Category.DEVICE,
            "observe_error",
            "Multiple devices connected. Run autocruise doctor --devices to list them, "
            "then select one with --serial <serial>.",
        )
    message = exc.message[:120]
    if exc.code == "app_crashed" or any(
        s in message.lower() for s in ("lost connection to the application", "not running")
    ):
        return StopExecution(Category.APPLICATION, "app_crashed", f"app_crashed({message})")
    code = (
        "transport_error"
        if exc.code == "transport_error" or exc.status_code in (502, 503, 504)
        else "observe_error"
    )
    return StopExecution(Category.DEVICE, code, f"observe_error({exc.code}: {message})")


def provider_error(exc: Exception) -> StopExecution:
    status = getattr(exc, "status_code", None)
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    temporary = isinstance(exc, (TimeoutError, ConnectionError, httpx.TransportError)) or status in (
        429,
        502,
        503,
        504,
    )
    return StopExecution(
        Category.PROVIDER,
        "provider_transient" if temporary else "provider_error",
        f"Provider request failed ({type(exc).__name__})",
    )
