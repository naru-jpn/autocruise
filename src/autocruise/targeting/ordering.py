"""Visual order is evidence for review only. Touch dispatch may differ."""

from .models import Evidence, Reason, Region


def ahead(evidence: Evidence, a: Region, b: Region) -> Reason | None:
    tree = evidence.hierarchy
    if not tree:
        return None
    left, right = tree.paths[a.index], tree.paths[b.index]
    first, second = tree.nodes[left].window, tree.nodes[right].window
    if first != second:
        if (
            first
            and second
            and first.display_id is not None
            and first.display_id == second.display_id
            and first.id is not None
            and second.id is not None
            and first.id != second.id
            and first.layer is not None
            and second.layer is not None
            and first.layer > second.layer
        ):
            return "window_layer"
        return None
    for depth, (x, y) in enumerate(zip(left, right, strict=False), 1):
        if x == y:
            continue
        # Separate roots without window identity may be merged app/system trees.
        if depth == 1 and tree.nodes[()].type.lower() == "hierarchy":
            return None
        one, two = tree.nodes[left[:depth]], tree.nodes[right[:depth]]
        if (
            one.drawing_order is not None
            and two.drawing_order is not None
            and one.drawing_order > two.drawing_order
        ):
            return "drawing_order"
        break
    return None


def prioritize(evidence: Evidence, hits: list[Region]) -> tuple[Reason, ...]:
    """Promote only a unique frontmost candidate. Avoid quadratic pairwise sorting."""
    lead = hits[0]
    for item in hits[1:]:
        if ahead(evidence, item, lead):
            lead = item
    reasons = []
    for other in hits:
        if other is lead:
            continue
        reason = ahead(evidence, lead, other)
        if not reason:
            return ("unknown_order",)
        if reason not in reasons:
            reasons.append(reason)
    hits.remove(lead)
    hits.insert(0, lead)
    return tuple(reasons)
