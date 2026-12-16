"""Recognize narrow iOS structures within one validated observation."""

from autocruise.core.hierarchy import Hierarchy, Path

from .models import Context


def background_scrolls(tree: Hierarchy, context: Context) -> set[Path]:
    """Only the observed idle switcher pattern qualifies. Keep other system windows."""
    windows = [p for p, n in tree.nodes.items() if n.switcher and n.visible]
    if len(windows) != 1:
        return set()
    window = windows[0]
    width, height = context.width, context.height
    scrolls = {}
    status_bar = False
    for path, node in tree.nodes.items():
        if not node.visible:
            continue
        if node.type in ("Alert", "Sheet", "Menu", "Keyboard"):
            return set()
        if path[:1] != window:
            continue
        if node.type == "StatusBar":
            status_bar = True
        if node.role == "scroll":
            if (
                node.type != "ScrollView"
                or not node.enabled
                or not node.frame
                or node.source != "springboard"
            ):
                return set()
            scrolls[path] = node.frame
    if not status_bar or len(scrolls) != 2:
        return set()
    frames = set(scrolls.values())
    if frames != {(0, 0, width, height), (0, -height / 2, width, 1.5 * height)}:
        return set()
    return set(scrolls)


def shared_cell_bounds(tree: Hierarchy, target: Path) -> bool:
    """A row-sized accessibility button may only respond over its caption."""
    button = tree.nodes[target]
    if button.type != "Button" or button.role != "tap":
        return False
    for depth in range(len(target) - 1, 0, -1):
        node = tree.nodes[target[:depth]]
        if node.type == "Cell" and node.role == "tap" and node.visible and node.frame == button.frame:
            return True
    return False
