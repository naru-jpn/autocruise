"""Replay events distinguish scenario indices from emitted trace numbers."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from autocruise.core.models import TraceStep

EventKind = Literal[
    "run_started", "step_started", "trace", "step_passed", "step_recovered", "step_failed", "run_finished"
]


@dataclass(frozen=True)
class RunEvent:
    kind: EventKind
    run_id: str
    index: int | None = None  # Zero-based index in the expanded scenario.
    trace: TraceStep | None = None


EventSink = Callable[[RunEvent], None]
