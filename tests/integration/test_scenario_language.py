"""Public scenario syntax, source preservation and strict selection."""

from pathlib import Path

import pytest

from autocruise.cli.targets import scenarios
from autocruise.core.models import Action, Element, Frame, Observation, StepDecision, TraceStep
from autocruise.scenarios.compiler import compile_document
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.resolver import resolve_scenario_step


@pytest.mark.parametrize(
    "step",
    [
        "tap: {}",
        "tap: {txet: Open}",
        "tap: {id: x, id: y}",
        "tap: {id: x, index: -1}",
        "tap: {point: {x: 4, y: 5}}",
        "tap: {id: open, point: {x: 2,y: 3}, reason: canvas}",
        "tap: {id: x, timeout: 3}",
        "expect: {}",
        "expect: {all: []}",
        "expect: {visible: {id: x}, timeout: 1s, for: 2s}",
        "expect: {visible: {id: x}, hidden: {id: x}}",
        "type: {into: focused, secret: PASS, text: pw}",
        "tap: {text: ok}\n    back: {}",
        "include: ../outside",
        "action: tap",
        "expect: {audio: {save_clip: true}}",
        "tap: {text: '${HOME}'}",
    ],
)
def test_invalid_syntax(tmp_path, step):
    p = tmp_path / "test.yaml"
    p.write_text(f"name: test\nsteps:\n  - {step}")
    with pytest.raises(ValueError):
        load_scenario(p)


def test_flow_binding_keeps_source_and_scope(tmp_path):
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows/nav.yaml").write_text("""
name: Navigate
inputs:
  label: {required: true}
steps:
  - tap: {text: "${label}"}
""")
    p = tmp_path / "case.yaml"
    p.write_text("""
name: case
vars: {label: Home}
steps:
  - include: {flow: nav, with: {label: "${label}"}}
  - include: {flow: nav, with: {label: Settings}}
  - expect: {visible: {text: "${label}"}}
""")
    sc = load_scenario(p, variables={"label": "Account"})
    assert [s.locator.text for s in sc.steps[:2]] == ["Account", "Settings"]
    assert sc.steps[-1].condition.visible.text == "Account"
    assert sc.steps[0].origin.endswith("flows/nav.yaml")
    assert sc.steps[1].parent_position == 1
    p.write_text("name: test\nsteps: [{include: nav}]")
    with pytest.raises(ValueError, match="Missing input"):
        load_scenario(p)


def test_exact_and_ambiguous_matches(tmp_path):
    p = tmp_path / "test.yaml"
    p.write_text("""
name: Match
steps:
  - tap: {id: b, text: Item 1}
  - tap: {text: Item 3}
  - tap: {contains: Item}
  - tap: {contains: Item, index: 0}
  - expect:
      all:
        - visible: {text: Item 1}
        - hidden: {id: missing}
        - any:
            - visible: {role: icon}
            - visible: {id: b}
""")
    obs = Observation(
        step=1,
        elements=[
            Element(
                index=i,
                role="button",
                id=k,
                text=f"Item {i + 1}",
                frame=Frame(x=0, y=10 - i, width=1, height=1),
            )
            for i, k in enumerate(["a", "b"])
        ],
    )
    answers = [resolve_scenario_step(s, obs) for s in load_scenario(p).steps]
    assert answers[0][0] is answers[1][0] is None
    assert "ambiguous_target" in answers[2][1]
    assert answers[3][0].target == 1
    assert answers[4][0].kind == "done"


def test_handler_scope(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("autocruise.toml").write_text('[defaults]\nhandlers=["default"]\n[profiles.qa]\nhandlers=["qa"]')
    Path("handlers").mkdir()
    Path("suites").mkdir()
    for name in ("default", "suite", "qa", "local"):
        Path(f"handlers/{name}.yaml").write_text(
            f"name: {name}\nwhen: {{visible: {{id: popup}}}}\nfail: fail"
        )
    p = Path("case.yaml")
    p.write_text("name: demo\nsteps: [{back: {}}]")
    suite = Path("suites/test.yaml")
    suite.write_text("name: test\nprofile: qa\nhandlers: [suite]\nscenarios: [case.yaml]")
    assert load_scenario(p).active_handlers[0].name == "default"
    assert load_scenario(p, profile="qa").active_handlers[0].name == "qa"
    assert scenarios([suite])[0].source.active_handlers[0].name == "suite"
    p.write_text(p.read_text() + "\nhandlers: [local]")
    assert scenarios([suite])[0].source.active_handlers[0].name == "local"
    p.write_text(p.read_text().replace("[local]", "[]"))
    assert not scenarios([suite])[0].source.active_handlers


def test_compile_does_not_serialize_typed_values(tmp_path):
    record = TraceStep(
        run_id="abc",
        step=1,
        platform="ios",
        goal="do it",
        image="frame",
        elements=[],
        decision=StepDecision(source="s0", action=Action(kind="type", text="do-not-copy")),
    )
    p = tmp_path / "case.yaml"
    save_scenario(compile_document([record], name="Test"), p)
    assert "do-not-copy" not in p.read_text() and "secret: INPUT_1" in p.read_text()
