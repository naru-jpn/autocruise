"""Trace-to-scenario compiler (anchor extraction & `tap_xy` -> `locator` promotion)."""

from __future__ import annotations

from pathlib import Path

from autocruise.core.models import Element, TraceStep
from autocruise.core.text import normalize_match_text
from autocruise.evidence.store import load_trace_steps
from autocruise.scenarios.locators import suggest
from autocruise.scenarios.models import (
    _PURE_CLOCK_RE,
    _STATUS_BAR_NOISE,
    Locator,
    Scenario,
    ScenarioStep,
    is_resource_label,
)
from autocruise.scenarios.spec import Expect
from autocruise.verification.assertions import ScreenExpect


def _pick_static_anchors(elements: list[Element], *, max_anchors: int = 4) -> list[str]:
    """Select short, stable UI labels (headers, buttons, tabs) while ignoring dynamic feed text."""
    candidates: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for el in elements:
        if el.role == "scroll" or not el.text:
            continue
        if "\n" in el.text:
            continue
        compact = " ".join(el.text.split())
        if not (2 <= len(compact) <= 20):
            continue
        if compact in _STATUS_BAR_NOISE:
            continue
        norm = normalize_match_text(compact)
        if _PURE_CLOCK_RE.match(norm):
            continue
        if "#" in norm:
            continue
        if compact in seen:
            continue
        seen.add(compact)
        resource_rank = 1 if is_resource_label(compact) else 0
        y = el.frame.y if el.frame is not None else 999.0
        y_priority = 0 if 40 <= y <= 260 else (1 if y < 700 else 2)
        candidates.append((resource_rank, y_priority, compact))

    candidates.sort(key=lambda item: (item[0], item[1]))
    return [text for _, _, text in candidates[:max_anchors]]


def _find_element_at_xy(
    elements: list[Element],
    x: float,
    y: float,
    *,
    tolerance: float = 4.0,
) -> Element | None:
    """Return the most specific identifiable element containing `(x, y)`, preferring `id`."""
    hits: list[tuple[int, float, Element]] = []
    for el in elements:
        if el.role == "scroll" or el.frame is None:
            continue
        if not (el.id or el.text.strip() or el.selector):
            continue
        f = el.frame
        if f.width <= 0 or f.height <= 0:
            continue
        if (f.x - tolerance) <= x <= (f.x + f.width + tolerance) and (f.y - tolerance) <= y <= (
            f.y + f.height + tolerance
        ):
            id_rank = 0 if el.id else 1
            area = f.width * f.height
            hits.append((id_rank, area, el))
    if not hits:
        return None
    hits.sort(key=lambda item: (item[0], item[1]))
    return hits[0][2]


def replayable_steps(steps: list[TraceStep]) -> list[TraceStep]:
    """Never turn past recovery actions into deterministic scenario steps."""
    result = []
    for step in steps:
        action = step.decision.action
        if step.action_error is not None or action.kind == "escalate":
            raise ValueError("Cannot replay an incomplete trace with failed or escalated actions.")
        if step.decision.escalation_reason == "replay_recovery":
            continue
        targeted = action.kind == "tap" or (action.kind == "type" and action.target is not None)
        if targeted and (action.target is None or not 0 <= action.target < len(step.elements)):
            raise ValueError("Cannot replay a trace with invalid action targets.")
        if action.kind == "tap_xy" and (action.x is None or action.y is None):
            raise ValueError("Cannot replay an incomplete coordinate tap.")
        if action.kind == "type" and action.text is None:
            raise ValueError("Cannot replay a type action without text.")
        result.append(step)
    if not result:
        raise ValueError("The trace contains no replayable steps.")
    return result


def compile_trace_steps(
    recorded_steps: list[TraceStep],
    *,
    name: str,
    app: str | None = None,
) -> Scenario:
    """Compile raw `TraceStep` records into a clean, human-editable `Scenario`."""
    resolved_app = app or next((s.current_app for s in recorded_steps if s.current_app), "")
    platform = next((s.platform for s in recorded_steps if s.platform), "")

    compiled: list[ScenarioStep] = []
    for step in recorded_steps:
        if step.action_error is not None or step.decision.escalation_reason == "replay_recovery":
            continue
        act = step.decision.action
        if act.kind == "escalate":
            continue

        if act.kind == "done":
            anchors = _pick_static_anchors(step.elements, max_anchors=4)
            compiled.append(
                ScenarioStep(
                    action="assert",
                    intent=step.goal,
                    expect=ScreenExpect(
                        app=step.current_app or resolved_app,
                        any_text=anchors,
                    ),
                )
            )
            continue

        if act.kind == "tap":
            if act.target is None or not (0 <= act.target < len(step.elements)):
                continue
            el = step.elements[act.target]
            loc = (
                unique_locator(el, step.elements)
                if act.at is not None
                else Locator(
                    id=el.id,
                    role=el.role,
                    text=" ".join(el.text.split())[:60],
                    selector=el.selector,
                    frame=el.frame,
                )
            )
            compiled.append(
                ScenarioStep(
                    action="tap",
                    at=act.at,
                    intent=step.goal,
                    locator=loc,
                )
            )
            continue

        if act.kind == "tap_xy" and act.x is not None and act.y is not None:
            hit = _find_element_at_xy(step.elements, act.x, act.y)
            if hit is not None:
                compiled.append(
                    ScenarioStep(
                        action="tap",
                        intent=step.goal,
                        locator=Locator(
                            id=hit.id,
                            role=hit.role,
                            text=" ".join(hit.text.split())[:60],
                            selector=hit.selector,
                            frame=hit.frame,
                        ),
                    )
                )
                continue

        anchors = _pick_static_anchors(step.elements, max_anchors=3)
        guard = (
            ScreenExpect(app=step.current_app or resolved_app, any_text=anchors)
            if (anchors or step.current_app)
            else None
        )
        loc = None
        if act.kind == "type" and act.target is not None and 0 <= act.target < len(step.elements):
            el = step.elements[act.target]
            loc = Locator(
                id=el.id,
                role=el.role,
                text=" ".join(el.text.split())[:60],
                selector=el.selector,
                frame=el.frame,
            )
        compiled.append(
            ScenarioStep(
                action=act.kind,
                swipe=act.swipe,
                intent=step.goal,
                locator=loc,
                x=act.x,
                y=act.y,
                tap_xy_reason="missing_id" if act.kind == "tap_xy" else "",
                text=act.text,
                guard=guard,
            )
        )

    return Scenario(
        name=name,
        app=resolved_app,
        platform=platform,
        steps=compiled,
    )


def compile_traces_to_scenario(
    trace_files: list[Path],
    *,
    name: str | None = None,
    app: str | None = None,
) -> Scenario:
    """Compile one or more `trace.jsonl` files into a single `Scenario`."""
    all_steps: list[TraceStep] = []
    for tf in trace_files:
        all_steps.extend(load_trace_steps(tf))
    scenario_name = name or (trace_files[0].parent.name if len(trace_files) == 1 else "compiled-scenario")
    return compile_document(all_steps, name=scenario_name, app=app)


def unique_locator(el, elements):
    for candidate in suggest(el, elements):
        if candidate.recommended:
            return Locator(**candidate.target.model_dump(exclude_none=True))
    raise ValueError("No unique locator for a recorded target. Add an ID or review the trace.")


def compile_document(records, *, name, app=None):
    """Produce a reviewable test. Never copy typed values into the document."""
    steps = []
    typed = []
    for record in records:
        if record.action_error or record.handler or record.decision.escalation_reason == "replay_recovery":
            continue
        act = record.decision.action
        if act.kind == "escalate":
            continue
        if act.kind == "done":
            visible = None
            for el in record.elements:
                if el.id and sum(other.id == el.id for other in record.elements) == 1:
                    visible = {"id": el.id}
                    break
            if not visible and not typed:
                anchors = _pick_static_anchors(record.elements, max_anchors=1)
                if anchors:
                    visible = {
                        "text": next(
                            el.text for el in record.elements if " ".join(el.text.split()) == anchors[0]
                        )
                    }
            if visible:
                steps.append(ScenarioStep(action="assert", condition=Expect(visible=visible, review=True)))
            continue
        if act.kind in ("tap", "type"):
            el = next((e for e in record.elements if e.index == act.target), None)
            if el is None and (act.kind == "tap" or act.target is not None):
                raise ValueError(f"Invalid target at trace step {record.step}.")
            loc = unique_locator(el, record.elements) if el else None
            if act.kind == "type":
                typed.append(act.text)
                steps.append(ScenarioStep(action="type", locator=loc, secret=f"INPUT_{len(typed)}"))
            else:
                steps.append(ScenarioStep(action="tap", locator=loc, at=act.at))
        elif act.kind == "tap_xy":
            hit = _find_element_at_xy(record.elements, act.x, act.y)
            if hit:
                steps.append(ScenarioStep(action="tap", locator=unique_locator(hit, record.elements)))
            else:
                steps.append(ScenarioStep(action="tap_xy", x=act.x, y=act.y, tap_xy_reason="missing_id"))
        else:
            steps.append(ScenarioStep(action=act.kind, swipe=act.swipe))
    if not steps:
        raise ValueError("No reliable steps. Add an explicit expectation.")
    doc = Scenario(name=name, app=app or "", steps=steps)
    literals = [
        v
        for step in steps
        if step.locator
        for v in (step.locator.id, step.locator.text, step.locator.selector)
    ]
    literals.extend(step.condition.visible.id for step in steps if step.condition and step.condition.visible)
    if any(value in label for value in typed if value for label in literals if label):
        raise ValueError("An input value appears in the generated document. Review the recording.")
    return doc
