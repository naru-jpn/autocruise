"""Validate an optional rein observation mapping before assigning any parent links."""

from math import isfinite

from autocruise.core.hierarchy import Hierarchy, Node, Path, Window
from autocruise.core.models import Element


def _field(data, key, kind):
    value = data.get(key)
    if value is not None and type(value) is not kind:
        raise ValueError("Invalid native field")
    return value


def _frame(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise TypeError("Invalid node frame")
    values = tuple(raw.get(key) for key in ("x", "y", "width", "height"))
    if not all(type(v) in (float, int) and isfinite(v) for v in values):
        raise ValueError("Invalid node bounds")
    return values


def _window(raw):
    if not isinstance(raw, dict):
        raise TypeError("Invalid window")
    return Window(
        _field(raw, "id", int),
        _field(raw, "layer", int),
        _field(raw, "type", int),
        _field(raw, "displayId", int),
        _field(raw, "active", bool),
        _field(raw, "focused", bool),
    )


def parse_hierarchy(value: dict, elements: list[Element]) -> Hierarchy | None:
    rows = value.get("elements") or []
    if "hierarchy" not in value and not any("nodePath" in row for row in rows):
        # Older hosts can silently ignore include=hierarchy.
        return None
    nodes: dict[Path, Node] = {}
    sources = {}
    stack = [((), value.get("hierarchy"), None, None)]
    while stack:
        path, raw, window, source = stack.pop()
        if not isinstance(raw, dict) or len(path) > 256:
            raise ValueError("Invalid hierarchy")
        if "window" in raw:
            window = _window(raw["window"])
        attrs = raw.get("attrs")
        if isinstance(attrs, dict) and "treeSource" in attrs:
            origin = attrs["treeSource"]
            source = origin if origin in ("application", "springboard") else None
        switcher = (
            len(path) == 1
            and source == "springboard"
            and raw.get("type") == "Window"
            and raw.get("id") == "SBSwitcherWindow:Main"
        )
        sources[path] = raw
        nodes[path] = Node(
            _field(raw, "type", str) or "",
            _field(raw, "role", str) or "",
            _frame(raw.get("frame")),
            _field(raw, "visible", bool),
            _field(raw, "enabled", bool),
            _field(raw, "drawingOrder", int),
            window,
            source,
            switcher,
        )
        children = raw.get("children", [])
        if not isinstance(children, list):
            raise TypeError("Invalid children")
        stack.extend(((*path, i), child, window, source) for i, child in enumerate(children))

    paths = []
    seen = set()
    for row, el in zip(rows, elements, strict=True):
        offsets = row.get("nodePath")
        if not isinstance(offsets, list) or not all(type(i) is int and i >= 0 for i in offsets):
            raise ValueError("Invalid source path")
        path = tuple(offsets)
        node = nodes.get(path)
        frame = el.frame
        if (
            node is None
            or path in seen
            or frame is None
            or node.frame != (frame.x, frame.y, frame.width, frame.height)
            or sources[path].get("id", "") != el.id
            or any(
                sources[path].get(flag, False) is not getattr(el, flag)
                for flag in ("checked", "selected", "focused")
            )
            or node.type != el.type
            or node.role != el.role
            or node.visible is not True
            or node.enabled != (not el.disabled)
        ):
            raise ValueError("Inconsistent source mapping")
        paths.append(path)
        seen.add(path)
    hierarchy = Hierarchy(nodes, tuple(paths))
    hierarchy.link_parents(elements)
    return hierarchy
