"""Resolve one observation without device I/O or locator generation."""

from .geometry import contains, valid
from .models import Context, Evidence, Point, Reason, Region, Resolution
from .ordering import prioritize
from .structure import background_scrolls, shared_cell_bounds

CONTROLS = frozenset(
    [
        "tap",
        "button",
        "link",
        "switch",
        "toggle",
        "input",
        "textfield",
        "text_field",
        "checkbox",
        "radio",
        "slider",
    ]
)


def actionable(item: Region) -> bool:
    return not item.disabled and item.role in CONTROLS


def stale(reason: Reason) -> Resolution:
    return Resolution(status="stale", reasons=(reason,))


def resolve_target(evidence: Evidence, point: Point, context: Context) -> Resolution:
    source = evidence.context
    if (source.orientation, source.width, source.height) != (
        context.orientation,
        context.width,
        context.height,
    ):
        return stale("orientation_changed")
    if source != context:
        return stale("context_changed")
    if not valid(point, context):
        return stale("invalid_geometry")
    tree = evidence.hierarchy
    if tree and len(tree.paths) != len(evidence.regions):
        return stale("invalid_mapping")
    hits = []
    for index, item in enumerate(evidence.regions):
        if item.index != index:
            return stale("invalid_mapping")
        if contains(item.bounds, point):
            hits.append(item)
    if not hits:
        return Resolution(status="unmatched", reasons=("no_matching_element",))
    hits.sort(key=lambda item: (not actionable(item), item.bounds[2] * item.bounds[3], item.index))
    controls = [item for item in hits if actionable(item)]
    if not controls:
        return Resolution(
            status="unmatched",
            candidates=tuple(item.index for item in hits),
            reasons=("no_actionable_element",),
        )
    # A known enclosing scroll container is a normal part of a button hit.
    # Never infer containment from the relative sizes of two frames.
    competing = hits
    if tree:
        target_path = tree.paths[controls[0].index]
        ignored = set()
        if (
            len(controls) == 1
            and tree.nodes[()].source == "application"
            and tree.nodes[target_path].source == "application"
        ):
            ignored = background_scrolls(tree, context)
        # Only discard containers shared by every candidate. Picking the
        # first control as the sole reference makes the result order-dependent.
        common = target_path
        for control in controls[1:]:
            other = tree.paths[control.index]
            while common and common != other[: len(common)]:
                common = common[:-1]
        competing = [
            item
            for item in hits
            if tree.paths[item.index] not in ignored
            and not (
                item.role == "scroll"
                and not item.disabled
                and common[: len(tree.paths[item.index])] == tree.paths[item.index]
            )
        ]
    reasons: list[Reason] = []
    if tree and len(controls) == 1 and shared_cell_bounds(tree, target_path):
        reasons.append("shared_cell_bounds")
    if len(controls) > 1:
        reasons.append("overlapping_controls")
    if len(competing) > len(controls):
        reasons.append("possible_touch_interceptor")
    if tree and len(competing) == 1:
        # Summary pruning may have removed an overlapping leaf. A caption
        # folded into this control belongs to its own branch.
        for path, node in tree.nodes.items():
            if not node.visible or not contains(node.frame, point) or path == target_path or path in ignored:
                continue
            ancestor = path == target_path[: len(path)]
            descendant = path[: len(target_path)] == target_path
            if node.role in CONTROLS or (
                not ancestor and not descendant and (node.role or node.drawing_order is not None)
            ):
                reasons.append("possible_touch_interceptor")
                break
    if reasons:
        reasons.extend(prioritize(evidence, competing))
        return Resolution(
            status="ambiguous", candidates=tuple(item.index for item in competing), reasons=tuple(reasons)
        )
    return Resolution(
        status="resolved", candidates=(controls[0].index,), reasons=("single_actionable_candidate",)
    )
