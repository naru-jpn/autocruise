"""Provider boundary. Only prepare may change the native capture plan."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from autocruise.core.models import DeviceInfo

from .events import AudioEvent, VideoEvent


@dataclass(frozen=True, slots=True)
class CapturePlan:
    """Outputs required for this operation, declared before acting on the device."""

    video: bool = False
    audio: bool = False

    def __post_init__(self) -> None:
        if not (self.video or self.audio):
            raise ValueError("Skip capture when no outputs are needed")


class PreparedCapture(Protocol):
    """Start and stop delivery without disturbing another output.

    Emit events in order per channel. Entry may emit synchronously. On failure,
    unwind partial startup. Exit must stop the producer or detach its callback.
    """

    def video(self, emit: Callable[[VideoEvent], None]) -> AbstractContextManager[None]: ...

    def audio(self, emit: Callable[[AudioEvent], None]) -> AbstractContextManager[None]: ...


class CaptureProvider(Protocol):
    """Own native acquisition for one resolved device until the context exits."""

    def prepare(self, device: DeviceInfo, plan: CapturePlan) -> AbstractContextManager[PreparedCapture]: ...
