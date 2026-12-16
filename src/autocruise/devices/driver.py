"""Declare the device operations used by the execution engine."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from autocruise.core.models import (
    Action,
    ActionOutcome,
    DeviceInfo,
    Element,
    Observation,
)


@runtime_checkable
class ReviewDriver(Protocol):
    """Optional detailed read for explicit inspection and recovery."""

    def observe_for_review(self, device: DeviceInfo, step: int) -> Observation: ...


class DeviceDriver(Protocol):
    """Minimal subset of `ReinClient` needed by `Router` (easy to mock in tests)."""

    def observe(self, device: DeviceInfo, step: int) -> Observation: ...

    def act(
        self,
        device: DeviceInfo,
        action: Action,
        elements: list[Element],
    ) -> ActionOutcome | None: ...
