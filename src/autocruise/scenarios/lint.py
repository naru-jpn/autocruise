"""Identify fragile locators in scenario steps."""

from __future__ import annotations

from pydantic import BaseModel, Field

from autocruise.scenarios.models import (
    LocatorHealth,
    Scenario,
    ScenarioActionKind,
    ScenarioStep,
)


class StepLintResult(BaseModel):
    """Locator fragility diagnostic for a single `ScenarioStep`."""

    index: int
    action: ScenarioActionKind
    health: LocatorHealth
    code: str = ""
    message: str = ""


class ScenarioLintReport(BaseModel):
    """Summary of locator health across all steps in a `Scenario`."""

    scenario_name: str
    strong: int = 0
    medium: int = 0
    weak: int = 0
    warnings: list[str] = Field(default_factory=list)
    steps: list[StepLintResult] = Field(default_factory=list)

    @property
    def has_weak(self) -> bool:
        return self.weak > 0


def lint_step(step: ScenarioStep, index: int) -> StepLintResult:
    """Evaluate how portable / device-independent a single scenario step is."""
    if step.action == "tap":
        loc = step.locator
        if loc is None:
            return StepLintResult(
                index=index,
                action=step.action,
                health="weak",
                code="missing_locator",
                message="Add a locator for this tap.",
            )
        if loc.id.strip():
            return StepLintResult(index=index, action=step.action, health="strong", code="id")
        if loc.text.strip() or loc.contains.strip() or loc.selector.strip() or loc.role.strip():
            return StepLintResult(index=index, action=step.action, health="medium", code="text")
        return StepLintResult(
            index=index,
            action=step.action,
            health="weak",
            code="frame_only",
            message="Add an ID or text to avoid relying on coordinates.",
        )

    if step.action == "tap_xy":
        if step.tap_xy_reason == "canvas":
            return StepLintResult(
                index=index,
                action=step.action,
                health="medium",
                code="tap_xy_canvas",
                message="Intentional coordinates for a canvas or game area.",
            )
        return StepLintResult(
            index=index,
            action=step.action,
            health="weak",
            code="tap_xy_fragile",
            message="Coordinate taps can break across devices. Add a stable accessibility ID.",
        )

    if step.action == "type":
        loc = step.locator
        if loc is not None and loc.id.strip():
            return StepLintResult(index=index, action=step.action, health="strong", code="id")
        return StepLintResult(index=index, action=step.action, health="medium", code="text")

    return StepLintResult(index=index, action=step.action, health="strong", code="non_positional")


def notices(scenario: Scenario):
    if not any(st.condition or st.expect or st.action == "ai_assert" for st in scenario.steps):
        yield "scenario.no_expect", "No explicit expectation.", None, None
    for i, st in enumerate(scenario.steps, 1):
        n = st.position + 1 if st.origin else i
        if st.locator and st.locator.nth is not None:
            yield "locator.positional", f"Step {n} uses a positional index.", st, None
        if st.condition and st.condition.review:
            yield "expect.review", f"Review the generated expectation at step {n}.", st, None
        if st.action == "tap_xy":
            yield "locator.coordinates", f"Step {n} uses device coordinates.", st, None
    for i, h in enumerate(scenario.active_handlers):
        if h.when.visible and not h.when.visible.id:
            yield (
                "handler.broad_trigger",
                f"Handler {h.name!r} has a broad trigger. Add a dialog-specific ID or condition.",
                None,
                i,
            )


def lint_scenario(scenario: Scenario) -> ScenarioLintReport:
    """Run locator fragility checks across all steps in a scenario."""
    results = [lint_step(st, i) for i, st in enumerate(scenario.steps)]
    warnings = [message for _, message, _, _ in notices(scenario)]
    return ScenarioLintReport(
        warnings=warnings,
        scenario_name=scenario.name,
        strong=sum(1 for r in results if r.health == "strong"),
        medium=sum(1 for r in results if r.health == "medium"),
        weak=sum(1 for r in results if r.health == "weak"),
        steps=results,
    )
