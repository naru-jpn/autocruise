"""Observation-local structure. Never retain native labels, values, selectors or attributes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Element

Path = tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Window:
    id: int | None
    layer: int | None
    type: int | None
    display_id: int | None
    active: bool | None
    focused: bool | None


@dataclass(frozen=True, slots=True)
class Node:
    type: str
    role: str
    frame: tuple[float, float, float, float] | None
    visible: bool | None
    enabled: bool | None
    drawing_order: int | None
    window: Window | None
    source: str | None = None
    switcher: bool = False


@dataclass(frozen=True, slots=True)
class Hierarchy:
    """Keys are original child offsets. An empty path identifies the root."""

    nodes: dict[Path, Node]
    paths: tuple[Path, ...]

    def source(self, index: int) -> Node | None:
        if not 0 <= index < len(self.paths):
            return None
        return self.nodes.get(self.paths[index])

    def parent(self, index: int) -> Node | None:
        if not 0 <= index < len(self.paths) or not self.paths[index]:
            return None
        return self.nodes.get(self.paths[index][:-1])

    def link_parents(self, elements: list[Element]) -> None:
        lookup = {path: i for i, path in enumerate(self.paths)}
        for element, path in zip(elements, self.paths, strict=True):
            element.parent_index = lookup.get(path[:-1]) if path else None
