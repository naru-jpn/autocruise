"""Resolve recorded actions and scenario locators against live elements."""

from __future__ import annotations

import math
import re

from autocruise.core.interaction import tap_position
from autocruise.core.models import (
    Action,
    Category,
    Element,
    InteractionPoint,
    Observation,
    TraceStep,
)
from autocruise.execution.failures import StopExecution
from autocruise.scenarios.models import ScenarioStep
from autocruise.targeting.resolver import CONTROLS

_DIGITS_RE = re.compile(r"\d+")
_PURE_CLOCK_RE = re.compile(r"^[\d:./\-\s#]+$")


def _norm_anchor_text(text: str) -> str:
    compact = " ".join(text.split())
    return _DIGITS_RE.sub("#", compact)


def _extract_anchors(elements: list[Element]) -> set[str]:
    """Extract stable text anchors (digit-normalized, excluding pure clock/number tokens)."""
    anchors: set[str] = set()
    for el in elements:
        if not el.text:
            continue
        norm = _norm_anchor_text(el.text)
        if len(norm) < 2 or _PURE_CLOCK_RE.match(norm):
            continue
        anchors.add(norm)
    return anchors


def screen_anchor_overlap(recorded: TraceStep, obs: Observation) -> float:
    """Compute how closely `obs` matches the recorded step's screen identity (0.0 .. 1.0)."""
    if recorded.current_app and obs.current_app and recorded.current_app != obs.current_app:
        return 0.0
    rec_anchors = _extract_anchors(recorded.elements)
    if not rec_anchors:
        return 1.0
    obs_anchors = _extract_anchors(obs.elements)
    return len(rec_anchors & obs_anchors) / len(rec_anchors)


def _frame_distance(a: Element, b: Element) -> float:
    if a.frame is None or b.frame is None:
        return float("inf")
    ax, ay = a.frame.center
    bx, by = b.frame.center
    return math.hypot(ax - bx, ay - by)


def _pick_closest(recorded_el: Element, candidates: list[Element]) -> Element:
    if len(candidates) == 1:
        return candidates[0]
    return min(candidates, key=lambda c: _frame_distance(recorded_el, c))


def _recorded_candidates(
    recorded_el: Element,
    current_elements: list[Element],
) -> list[Element]:
    """Locate `recorded_el` in `current_elements` via deterministic locator ranking:

    1. Exact `id` match (disambiguated by role)
    2. Exact `(role, digit-normalized text)` match
    3. Exact `selector` match
    """
    if recorded_el.id:
        by_id = [e for e in current_elements if e.id == recorded_el.id]
        if by_id:
            same_role = [e for e in by_id if e.role == recorded_el.role]
            return same_role or by_id

    if recorded_el.text:
        rec_norm = _norm_anchor_text(recorded_el.text)
        if not _PURE_CLOCK_RE.match(rec_norm):
            by_text = [
                e
                for e in current_elements
                if (not recorded_el.role or e.role == recorded_el.role)
                and e.text
                and _norm_anchor_text(e.text) == rec_norm
            ]
            if by_text:
                return by_text

    if recorded_el.selector:
        by_sel = [e for e in current_elements if e.selector == recorded_el.selector]
        if by_sel:
            return by_sel

    return []


def match_recorded_element(recorded_el: Element, current_elements: list[Element]) -> Element | None:
    """Rank possible matches for inspection. Replay requires a unique candidate."""
    hits = _recorded_candidates(recorded_el, current_elements)
    return _pick_closest(recorded_el, hits) if hits else None


def _positioned_tap(
    obs: Observation, element: Element, at: InteractionPoint
) -> tuple[Action | None, StopExecution | None]:
    if not 0 <= element.index < len(obs.elements) or obs.elements[element.index] is not element:
        return None, StopExecution(Category.INTERACTION, "stale_target", "The target index changed.")
    try:
        x, y = tap_position(element, at, obs.screen_width, obs.screen_height)
    except ValueError as exc:
        return None, StopExecution(Category.INTERACTION, "invalid_tap_position", str(exc))
    # A locator can be unique even while another control covers the requested point.
    for other in obs.elements:
        if other is element:
            continue
        role = other.role.lower()
        frame = other.frame
        if role in {"dialog", "alert", "modal"}:
            if element.parent_index == other.index:
                continue
            return None, StopExecution(
                Category.INTERACTION, "tap_obstructed", "A dialog may block the tap. Handle it first."
            )
        if (
            role in CONTROLS
            and frame
            and frame.x <= x < frame.x + frame.width
            and frame.y <= y < frame.y + frame.height
        ):
            return None, StopExecution(
                Category.INTERACTION, "tap_obstructed", "Another control overlaps the tap position."
            )
    return Action(kind="tap", target=element.index, at=at, x=x, y=y), None


def resolve_s0_action(
    recorded: TraceStep,
    obs: Observation,
    *,
    min_anchor_overlap: float = 0.5,
) -> tuple[Action | None, str | None]:
    """Attempt to resolve a recorded step deterministically on `obs` (zero model calls).

    Returns `(action, None)` if System 0 can safely execute, or `(None, reason)` if
    the current screen deviated and fallback is required.
    """
    rec_act = recorded.decision.action

    if rec_act.kind == "done":
        overlap = screen_anchor_overlap(recorded, obs)
        if overlap >= min_anchor_overlap:
            return Action(kind="done", reason=f"s0 replay done (overlap={overlap:.2f})"), None
        return None, f"done_screen_mismatch(overlap={overlap:.2f}<{min_anchor_overlap:.2f})"

    if rec_act.kind == "escalate":
        return None, "recorded_step_was_escalate"

    if rec_act.kind == "tap":
        if rec_act.target is None or not (0 <= rec_act.target < len(recorded.elements)):
            return None, f"invalid_recorded_target({rec_act.target})"
        rec_el = recorded.elements[rec_act.target]
        if rec_act.at is not None:
            if recorded.action_error:
                return None, "action_outcome_unknown"
            candidates = _recorded_candidates(rec_el, obs.elements)
            if rec_el.id:
                candidates = [el for el in candidates if el.id == rec_el.id]
            if len(candidates) != 1:
                return None, "target_ambiguous" if candidates else "target_missing"
            action, error = _positioned_tap(obs, candidates[0], rec_act.at)
            return action, str(error) if error else None
        matched = match_recorded_element(rec_el, obs.elements)
        if matched is None:
            label = rec_el.text[:24] or rec_el.id or rec_el.selector
            return None, f"element_not_found({rec_el.role}:{label})"
        return (
            Action(
                kind="tap",
                target=matched.index,
                reason=f"s0 matched [{rec_el.index}]->[{matched.index}]",
            ),
            None,
        )

    # For coordinate taps, scrolls, back, and typing: verify screen anchor overlap first
    # so we never fire a blind coordinate tap on an unexpected popup.
    overlap = screen_anchor_overlap(recorded, obs)
    if overlap < min_anchor_overlap:
        return None, f"screen_anchor_mismatch(overlap={overlap:.2f}<{min_anchor_overlap:.2f})"

    if rec_act.kind == "type":
        new_target: int | None = None
        if rec_act.target is not None and 0 <= rec_act.target < len(recorded.elements):
            rec_el = recorded.elements[rec_act.target]
            matched = match_recorded_element(rec_el, obs.elements)
            if matched is None:
                return None, f"input_element_not_found({rec_el.text[:24]})"
            new_target = matched.index
        return (
            Action(
                kind="type",
                target=new_target,
                text=rec_act.text,
                reason="s0 replay type",
            ),
            None,
        )

    return (
        rec_act.model_copy(update={"reason": f"s0 replay {rec_act.kind} (overlap={overlap:.2f})"}),
        None,
    )


def resolve_step(
    sc_step: ScenarioStep,
    obs: Observation,
    *,
    strict_locators: bool = False,
) -> tuple[Action | None, StopExecution | None]:
    """Deterministically resolve one declarative `ScenarioStep` against `obs`."""
    if sc_step.action == "tap_xy" and strict_locators and sc_step.tap_xy_reason != "canvas":
        return None, StopExecution(Category.POLICY, "strict_locators", "strict_locators_blocked_tap_xy")
    if sc_step.condition is not None:
        ok, reason = sc_step.condition.check(obs)
        return (
            (Action(kind="done", reason="expect passed"), None)
            if ok
            else (
                None,
                StopExecution(Category.VERIFICATION, "expect_failed", f"Expectation failed. {reason}"),
            )
        )
    if sc_step.guard is not None:
        ok, reason = sc_step.guard.check(obs)
        if not ok:
            return None, StopExecution(Category.VERIFICATION, "guard_failed", f"guard_failed({reason})")

    if (sc_step.origin or sc_step.at is not None) and sc_step.locator and sc_step.action in ("tap", "type"):
        loc = sc_step.locator.target()
        hits = loc.matches(obs.elements)
        if not hits:
            return None, StopExecution(Category.INTERACTION, "target_missing", loc.missing(obs.elements))
        if len(hits) > 1:
            return None, StopExecution(
                Category.INTERACTION,
                "target_ambiguous",
                f"Found {len(hits)} matching elements. Refine the locator or specify an index.",
            )
        if hits[0].disabled:
            return None, StopExecution(
                Category.INTERACTION,
                "target_disabled",
                "The matching element is disabled. Check the preceding steps.",
            )
        if sc_step.at is not None:
            return _positioned_tap(obs, hits[0], sc_step.at)
        return Action(kind=sc_step.action, target=hits[0].index, text=sc_step.text), None
    if sc_step.action == "assert":
        if sc_step.expect is None:
            return Action(kind="done", reason="s0 assert (empty)"), None
        ok, reason = sc_step.expect.check(obs)
        if ok:
            return Action(kind="done", reason="s0 assert passed"), None
        return None, StopExecution(Category.VERIFICATION, "expect_failed", f"assert_failed({reason})")

    if sc_step.action == "tap":
        if sc_step.locator is None:
            return None, StopExecution(Category.CONFIGURATION, "invalid_locator", "missing_locator_for_tap")
        if sc_step.locator.nth is not None:
            loc = sc_step.locator
            pool = [
                el
                for el in obs.elements
                if el.role != "scroll"
                and (not loc.id or el.id == loc.id)
                and (not loc.role or el.role == loc.role)
                and (not loc.text or _norm_anchor_text(loc.text) in _norm_anchor_text(el.text))
            ]
            pool.sort(
                key=lambda el: (
                    el.frame.y if el.frame is not None else 9999.0,
                    el.frame.x if el.frame is not None else 9999.0,
                    el.index,
                )
            )
            if 0 <= loc.nth < len(pool):
                chosen = pool[loc.nth]
                if chosen.disabled:
                    return None, StopExecution(Category.INTERACTION, "target_disabled")
                return (
                    Action(
                        kind="tap",
                        target=chosen.index,
                        reason=f"s0 scenario tap nth={loc.nth} [{chosen.index}]",
                    ),
                    None,
                )
            return None, StopExecution(
                Category.INTERACTION,
                "target_missing",
                f"nth_element_not_found(nth={loc.nth}, matches={len(pool)})",
            )
    if sc_step.action in ("tap", "type") and sc_step.locator:
        if sc_step.locator.id:
            hits = [el for el in obs.elements if el.id == sc_step.locator.id]
        else:
            hits = _recorded_candidates(sc_step.locator.to_element(), obs.elements)
        if not hits:
            return None, StopExecution(Category.INTERACTION, "target_missing", "element_not_found(locator)")
        if len(hits) > 1:
            return None, StopExecution(
                Category.INTERACTION, "target_ambiguous", f"ambiguous_target({len(hits)} matches)"
            )
        if hits[0].disabled:
            return None, StopExecution(Category.INTERACTION, "target_disabled")
        return Action(kind=sc_step.action, target=hits[0].index, text=sc_step.text), None

    return (
        Action(
            kind=sc_step.action,
            swipe=sc_step.swipe,
            x=sc_step.x,
            y=sc_step.y,
            text=sc_step.text,
            reason=f"s0 scenario {sc_step.action}",
        ),
        None,
    )


def resolve_scenario_step(sc_step: ScenarioStep, obs: Observation, *, strict_locators: bool = False):
    action, error = resolve_step(sc_step, obs, strict_locators=strict_locators)
    # Keep the historical marker for consumers of this string-based adapter.
    if error and error.code == "target_ambiguous":
        return action, f"ambiguous_target: {error}"
    return action, str(error) if error else None
