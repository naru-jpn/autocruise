from pathlib import Path

import pytest

from autocruise.core.models import Element, Frame
from autocruise.scenarios.compiler import unique_locator
from autocruise.scenarios.documents import parse
from autocruise.scenarios.locators import suggest
from autocruise.scenarios.spec import Target


def test_recommend_minimal_id_before_text_and_preserve_ambiguous_alternatives():
    item = Element(index=12, id="profile", role="tap", text="Open", disabled=True)
    image = Element(index=8, id="profile", role="image")
    elements = [image, item]
    choices = suggest(item, elements)
    assert choices[0].matches == [8, 12]
    assert [c.yaml for c in choices if c.recommended] == ["{ id: profile, role: tap }"]
    assert unique_locator(item, elements).target() == choices[1].target
    assert [c.yaml for c in suggest(item, [item]) if c.target.id] == ["{ id: profile }"]
    assert not suggest(item.model_copy(), elements)


def test_position_uses_runner_order_and_never_promotes():
    def row(index, x):
        return Element(index=index, text="Delete", role="tap", frame=Frame(x=x, y=5, width=2, height=2))

    elements = [row(2, 40), row(9, 2), row(1, 40), Element(index=0, text="Delete", role="tap")]
    choices = suggest(elements[0], elements)
    assert not any(c.recommended for c in choices)
    assert choices[-1].target.index == 2
    assert choices[-1].matches == [2]
    assert choices[-1].total == 4
    with pytest.raises(ValueError, match="No unique"):
        unique_locator(elements[0], elements)


@pytest.mark.parametrize(
    "value", ["123", "2026-01-02", "null", "false", " a ", 'a: "b"\n# next', "続行 🛳", "a\u2028b😀"]
)
def test_yaml_roundtrip(value):
    item = Element(index=9, role="tap", text=value)
    choice = suggest(item, [item])[0]
    assert choice.recommended
    assert Target(**parse(choice.yaml, Path("test.yaml"))) == Target(text=value)


def test_no_input_or_template_in_candidates():
    field = Element(index=2, role="input", id="account", text="private", selector="field")
    label = Element(index=4, role="text", id="${var}", text="Hello private")
    elements = [field, label]
    assert [c.yaml for c in suggest(field, elements)] == ["{ id: account }", "{ role: input }"]
    assert not any(c.recommended for c in suggest(label, elements))
    assert [c.yaml for c in suggest(label, elements)] == ["{ role: text }"]


def test_driver_order_is_not_a_unique_identity():
    base = 'type=Button,text="Delete"'
    rows = [
        Element(index=i, text="Delete", role="tap", selector=base + suffix)
        for i, suffix in enumerate(("", "#1", "#2"))
    ]
    for row in rows:
        choices = suggest(row, rows)
        assert not any(c.recommended or c.target.selector for c in choices)
        assert choices[-1].target.index == row.index
    single = Element(index=5, role="tap", selector="type=Button")
    assert not any(c.recommended for c in suggest(single, [single]))
    literal = Element(index=6, role="tap", selector='id="item#2"')
    assert suggest(literal, [literal])[0].recommended
