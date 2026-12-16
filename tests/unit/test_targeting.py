"""Point targeting has no dependency on a driver, model, clock or server."""

from dataclasses import replace

import pytest

from autocruise.core.models import Element, Frame, Observation
from autocruise.devices.hierarchy import parse_hierarchy
from autocruise.targeting import Context, Evidence, Point, resolve_target

CTX = Context("device", "owner", "frame", 100, 200)
POINT = Point(x=20, y=20)
BOX = {"x": 10, "y": 10, "width": 30, "height": 30}


def node(role="", **fields):
    return {"role": role, "frame": BOX, "enabled": True, "visible": True, **fields}


def capture(root, paths):
    elements = []
    for i, path in enumerate(paths):
        source = root
        for offset in path:
            source = source["children"][offset]
        elements.append(
            Element(
                index=i,
                type=source.get("type", ""),
                role=source["role"],
                disabled=not source["enabled"],
                frame=Frame(**source["frame"]),
            )
        )
    tree = parse_hierarchy({"hierarchy": root, "elements": [{"nodePath": path} for path in paths]}, elements)
    return Evidence.capture(Observation(step=1, elements=elements, hierarchy=tree), CTX)


def single():
    return capture(node("tap"), [[]])


@pytest.mark.parametrize(
    "change",
    [
        {"device": "other"},
        {"session": "other"},
        {"snapshot": "b"},
        {"sequence": 1},
        {"orientation": 180},
        {"width": 200},
    ],
)
def test_context_change(change):
    result = resolve_target(single(), POINT, replace(CTX, **change))
    assert result.status == "stale" and not result.candidates and result.target is None


@pytest.mark.parametrize(
    ("x", "expected"),
    [
        (-1, "stale"),
        (9.9, "unmatched"),
        (10, "resolved"),
        (39.9, "resolved"),
        (40, "unmatched"),
        (100, "stale"),
    ],
)
def test_half_open_bounds(x, expected):
    result = resolve_target(single(), Point(x=x, y=10), CTX)
    assert result.status == expected
    assert result.target == (0 if expected == "resolved" else None)


def test_scroll_ancestor_and_folded_label():
    ev = capture(node("scroll", children=[node("tap", children=[node("text")])]), [[], [0]])
    assert resolve_target(ev, POINT, CTX).target == 1
    assert resolve_target(replace(ev, hierarchy=None), POINT, CTX).status == "ambiguous"


@pytest.mark.parametrize("role", ["text", "tap", "scroll"])
def test_unavailable_control(role):
    res = resolve_target(capture(node(role, enabled=False), [[]]), POINT, CTX)
    assert res.status == "unmatched" and res.candidates == (0,) and res.target is None


@pytest.mark.parametrize("role", ["tap", "text"])
def test_compare_original_branches_and_keep_listener(role):
    root = node(
        children=[
            node(drawingOrder=0, children=[node("tap", drawingOrder=9)]),
            node(drawingOrder=1, children=[node(role, drawingOrder=0)]),
        ]
    )
    ev = capture(root, [[0, 0], [1, 0]])
    result = resolve_target(ev, POINT, CTX)
    assert result.target is None and result.status == "ambiguous"
    assert result.candidates == (1, 0) and "drawing_order" in result.reasons
    assert "possible_touch_interceptor" in resolve_target(capture(root, [[0, 0]]), POINT, CTX).reasons


@pytest.mark.parametrize(
    "display,layer,reason",
    [(0, 1, "window_layer"), (1, 1, "unknown_order"), (0, 0, "unknown_order"), (None, 1, "unknown_order")],
)
def test_window_order_requires_same_display(display, layer, reason):
    ev = capture(
        node(
            children=[
                node("tap", window={"id": 0, "displayId": 0, "layer": 0}),
                node("tap", window={"id": 1, "displayId": display, "layer": layer, "focused": False}),
            ]
        ),
        [[0], [1]],
    )
    result = resolve_target(ev, POINT, CTX)
    assert reason in result.reasons and result.target is None
    assert result.candidates[0] == int(reason == "window_layer")


def test_locator_identity_never_promotes_a_target():
    obs = Observation(
        step=1,
        elements=[
            Element(index=i, role="tap", frame=Frame(**BOX), id=key)
            for i, key in enumerate(["", "private-id"])
        ],
    )
    ev = Evidence.capture(obs, CTX)
    assert "private-id" not in repr(ev)
    result = resolve_target(ev, POINT, CTX)
    assert result.candidates == (0, 1) and result.status == "ambiguous"
    assert "unknown_order" in result.reasons


def test_pruned_nested_control_cannot_be_treated_as_a_caption():
    ev = capture(node("tap", children=[node("tap")]), [[]])
    result = resolve_target(ev, POINT, CTX)
    assert result.status == "ambiguous" and result.target is None
    assert result.candidates == (0,)


@pytest.mark.parametrize("reverse", [False, True])
def test_scroll_on_one_branch_remains_a_possible_interceptor(reverse):
    paths = [[0, 0], [1]]
    if reverse:
        paths.reverse()
    ev = capture(node(children=[node("scroll", children=[node("tap")]), node("tap")]), [*paths, [0]])
    result = resolve_target(ev, POINT, CTX)
    assert result.status == "ambiguous"
    assert 2 in result.candidates
    assert "possible_touch_interceptor" in result.reasons


def test_unrelated_scroll_views_do_not_become_parents_by_geometry():
    ev = capture(node(children=[node("tap"), node("scroll"), node("scroll")]), [[0], [1], [2]])
    result = resolve_target(ev, POINT, CTX)
    assert result.status == "ambiguous" and result.target is None
    assert result.candidates == (0, 1, 2)


def test_pruned_tappable_cell_and_same_size_button_do_not_prove_a_shared_action():
    ev = capture(node("tap", type="Cell", children=[node("tap", type="Button")]), [[0]])
    assert resolve_target(ev, POINT, CTX).status == "ambiguous"


def switcher_screen():
    scroll = node("scroll", type="ScrollView", frame={"x": 0, "y": 0, "width": 100, "height": 200})
    system = node(
        type="Window",
        id="SBSwitcherWindow:Main",
        attrs={"treeSource": "springboard"},
        children=[
            node(type="StatusBar"),
            scroll,
            {**scroll, "frame": {"x": 0, "y": -100, "width": 100, "height": 300}},
        ],
    )
    app = node(type="Window", children=[node(type="Other", children=[node("tap", type="Button")])])
    return node(type="Application", attrs={"treeSource": "application"}, children=[system, app])


def resolve_row(root):
    return resolve_target(capture(root, [[0, 1], [0, 2], [1, 0, 0]]), POINT, CTX)


def test_known_switcher_and_single_pruned_wrapper():
    screen = switcher_screen()
    assert resolve_row(screen).target == 2
    screen["children"][1]["children"][0].update(type="Cell", role="tap")
    result = resolve_row(screen)
    assert result.status == "ambiguous" and result.candidates == (2,)
    assert "shared_cell_bounds" in result.reasons


@pytest.mark.parametrize("kind", ["Alert", "Sheet", "Menu", "Keyboard"])
def test_modal_outside_point_blocks_structural_relaxation(kind):
    screen = switcher_screen()
    screen["children"].append(node(type=kind, attrs={"treeSource": "springboard"}, frame={**BOX, "x": 60}))
    assert resolve_row(screen).status == "ambiguous"


def test_switcher_signature_requires_origin_and_exact_structure():
    for patch in [{"attrs": {}}, {"id": "unknown"}, {"attrs": {"treeSource": "other"}}]:
        screen = switcher_screen()
        screen["children"][0].update(patch)
        assert resolve_row(screen).target is None
    screen = switcher_screen()
    screen["children"][0]["children"][1]["frame"]["height"] = 199
    assert resolve_row(screen).target is None
    screen = switcher_screen()
    screen["children"][0]["children"].append(node("text"))
    assert resolve_row(screen).target is None
