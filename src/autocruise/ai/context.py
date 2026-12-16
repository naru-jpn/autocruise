"""Shared UI observation context builder used across System 1, System 2, Router, and Replay."""

from __future__ import annotations

from autocruise.core.models import Element

MAX_ELEMENT_TEXT_CHARS = 50
MAX_CONTEXT_ELEMENTS = 120
INTERACTIVE_ROLES: frozenset[str] = frozenset({"tap", "toggle", "input"})


def _normalize_text(text: str, max_chars: int = MAX_ELEMENT_TEXT_CHARS) -> str:
    compact = " ".join(text.split())
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 1] + "…"


def element_description(el: Element) -> str:
    """Return a concise single-line description of a UI element."""
    parts = [el.role or el.type or "element"]
    if el.text:
        parts.append(_normalize_text(el.text))
    elif el.id:
        parts.append(f"id={_normalize_text(el.id)}")
    flags: list[str] = []
    if el.checked:
        flags.append("checked")
    if el.selected:
        flags.append("selected")
    if el.focused:
        flags.append("focused")
    if el.disabled:
        flags.append("disabled")
    if flags:
        parts.append(f"({', '.join(flags)})")
    return " ".join(parts)


def prioritize_elements(elements: list[Element], limit: int) -> list[Element]:
    """Keep interactive elements (`tap`/`toggle`/`input`) first when capping dense screens."""
    if len(elements) <= limit:
        return elements
    interactive = [el for el in elements if el.role in INTERACTIVE_ROLES]
    others = [el for el in elements if el.role not in INTERACTIVE_ROLES]
    selected = (interactive + others)[:limit]
    selected.sort(key=lambda el: el.index)
    return selected


def format_element_line(el: Element) -> str:
    """Format a single UI element for compact prompt context."""
    return f"[{el.index}] {element_description(el)}"


def build_context(
    goal: str,
    elements: list[Element],
    history: list[str] | None = None,
    *,
    current_app: str = "",
    max_history: int = 5,
    max_elements: int = MAX_CONTEXT_ELEMENTS,
) -> str:
    """Build shared text context used by System 1, System 2, and training export."""
    lines = [f"Goal: {goal}"]
    if current_app:
        lines.append(f"App: {current_app}")
    if history:
        recent = history[-max_history:]
        lines.append("History: " + " -> ".join(recent))
    if elements:
        shown = prioritize_elements(elements, max_elements)
        lines.append("Elements:")
        for el in shown:
            lines.append(format_element_line(el))
        if len(elements) > len(shown):
            lines.append(f"... ({len(elements) - len(shown)} more elements omitted)")
    else:
        lines.append("Elements: (none)")
    return "\n".join(lines)
