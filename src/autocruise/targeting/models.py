"""Immutable, observation-local evidence for point targeting."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, FiniteFloat

from autocruise.core.hierarchy import Hierarchy
from autocruise.core.models import Observation


class Point(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    x: FiniteFloat
    y: FiniteFloat


@dataclass(frozen=True, slots=True)
class Context:
    """The sequence must advance on input or a known change to the scene."""

    device: str
    session: str
    snapshot: str
    width: float
    height: float
    sequence: int = 0
    orientation: int = 0


@dataclass(frozen=True, slots=True)
class Region:
    index: int
    role: str
    disabled: bool
    bounds: tuple[float, float, float, float] | None


@dataclass(frozen=True, slots=True)
class Evidence:
    context: Context
    regions: tuple[Region, ...]
    hierarchy: Hierarchy | None

    @classmethod
    def capture(cls, obs: Observation, context: Context) -> "Evidence":
        regions = []
        for item in obs.elements:
            f = item.frame
            regions.append(
                Region(
                    item.index, item.role.lower(), item.disabled, (f.x, f.y, f.width, f.height) if f else None
                )
            )
        return cls(context, tuple(regions), obs.hierarchy)


Reason = Literal[
    "context_changed",
    "orientation_changed",
    "invalid_geometry",
    "invalid_mapping",
    "no_matching_element",
    "no_actionable_element",
    "single_actionable_candidate",
    "overlapping_controls",
    "shared_cell_bounds",
    "possible_touch_interceptor",
    "drawing_order",
    "window_layer",
    "unknown_order",
]


class Resolution(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: Literal["resolved", "ambiguous", "unmatched", "stale"]
    candidates: tuple[int, ...] = ()
    reasons: tuple[Reason, ...]

    @property
    def target(self) -> int | None:
        return self.candidates[0] if self.status == "resolved" else None
