"""Deterministic suggestions for a single observation, shared with trace compilation."""

import json
import re

from pydantic import BaseModel

from autocruise.core.models import Element

from .spec import Target


class Candidate(BaseModel):
    target: Target
    matches: list[int]
    recommended: bool
    yaml: str
    # Number of matches before applying a positional index.
    total: int


def scalar(value: str | int) -> str:
    if isinstance(value, int):
        return str(value)
    if re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9.-]*", value) and value.lower() not in {
        "true",
        "false",
        "null",
        "yes",
        "no",
        "on",
        "off",
    }:
        return value
    # Escape YAML line separators and control characters even inside double quotes.
    return re.sub(
        r"[\x7f-\x9f\u2028\u2029\ufffe\uffff]",
        lambda match: f"\\u{ord(match[0]):04x}",
        json.dumps(value, ensure_ascii=False),
    )


def suggest(selected: Element, elements: list[Element]) -> list[Candidate]:
    """Return ranked alternatives. Only a unique, non-positional identity can win."""
    inputs = {el.text for el in elements if el.text and el.role == "input"}
    fields = {
        key: value
        for key in ("id", "text", "role", "selector")
        if (value := getattr(selected, key)).strip()
        and "${" not in value
        and (key == "role" or not any(secret in value for secret in inputs))
    }
    # rein omits #0 on the first sibling. Both the bare base and its
    # numbered siblings depend on order, even if each string is unique.
    selector = fields.get("selector")
    if selector and (
        re.search(r"#\d+$", selector)
        or re.fullmatch(r"type=[^,]+", selector)
        or any(
            el.selector.startswith(selector + "#") and el.selector[len(selector) + 1 :].isdigit()
            for el in elements
        )
    ):
        fields.pop("selector")
    if selected.role == "input":
        fields.pop("text", None)
        fields.pop("selector", None)

    result = []
    winner = False
    fallback = None

    def evaluate(values, total=None):
        nonlocal winner, fallback
        target = Target(**values)
        hits = target.matches(elements)
        if not any(hit is selected for hit in hits):
            return
        unique = len(hits) == 1
        recommend = not winner and unique and target.index is None and set(values) != {"role"}
        winner |= recommend
        body = ", ".join(f"{key}: {scalar(value)}" for key, value in values.items())
        result.append(
            Candidate(
                target=target,
                matches=[hit.index for hit in hits],
                recommended=recommend,
                yaml="{ " + body + " }",
                total=total or len(hits),
            )
        )
        if not unique and (fallback is None or len(hits) < fallback.total):
            fallback = result[-1]

    for keys in (
        ("id",),
        ("id", "role"),
        ("id", "text"),
        ("text",),
        ("text", "role"),
        ("selector",),
        ("role",),
    ):
        if not fields.keys() >= set(keys):
            continue
        if len(keys) > 1 and any(c.total == 1 and c.target.model_fields_set == {keys[0]} for c in result):
            continue
        evaluate({key: fields[key] for key in keys})

    if not winner and fallback:
        values = fallback.target.model_dump(exclude_none=True)
        hits = fallback.target.matches(elements)
        hits.sort(key=Target.position)
        position = next(i for i, hit in enumerate(hits) if hit is selected)
        evaluate({**values, "index": position}, fallback.total)
    return result
