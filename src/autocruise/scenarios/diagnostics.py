"""Source locations in authored files. Lines and columns start at one, list indices at zero."""

from difflib import get_close_matches
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

VERBS = {"type", "tap", "vision", "expect", "back", "include", "swipe", "scroll"}
KEYS = sorted(
    VERBS
    | {
        "id",
        "text",
        "role",
        "selector",
        "contains",
        "index",
        "visible",
        "hidden",
        "timeout",
        "handlers",
        "steps",
        "inputs",
        "vars",
        "intent",
        "into",
        "secret",
        "flow",
        "with",
        "when",
        "limit",
        "for",
        "all",
        "any",
    }
)


class Location(BaseModel):
    path: str = ""
    field: list[str | int] = Field(default_factory=list)
    line: int | None = None
    column: int | None = None


class Diagnostic(Location):
    severity: Literal["error", "warning", "info"] = "error"
    code: str
    message: str
    related: list[Location] = Field(default_factory=list)
    variable: str | None = None
    replacement: str | None = None
    argument: str | None = None


def locate(data, path, field):
    node = data
    line = col = None
    for part in field:
        if isinstance(node, dict) and part in node:
            pos = node.lc.key(part) if hasattr(node, "lc") else None
        elif isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node):
            pos = node.lc.item(part) if hasattr(node, "lc") else None
        else:
            break
        if pos:
            line, col = pos[0] + 1, pos[1] + 1
        node = node[part]
    return Location(path=str(path), field=list(field), line=line, column=col)


def problem(data, path, field, code, message, **kwargs):
    return Diagnostic(**locate(data, path, field).model_dump(), code=code, message=message, **kwargs)


class InvalidDocument(ValueError):
    def __init__(self, issues):
        self.issues = issues
        first = issues[0]
        field = ".".join(map(str, first.field))
        super().__init__(f"{first.path}:{first.line or 1}:{first.column or 1} {field}: {first.message}")


def schema_issues(model, data, path, exc: ValidationError):
    """Suppress errors from union alternatives unrelated to the authored verb."""
    guide = "https://github.com/naru-jpn/autocruise/blob/main/docs/migration.md"
    steps = data.get("steps") if isinstance(data, dict) else None
    if isinstance(steps, list):
        for index, step in enumerate(steps):
            if isinstance(step, dict) and "action" in step:
                return [
                    problem(
                        data,
                        path,
                        ["steps", index, "action"],
                        "legacy.step",
                        "Legacy action/locator format. Use one verb per step, e.g. "
                        f"'- tap: {{ id: save }}' or '- include: to_home'. Migration guide: {guide}",
                    )
                ]
    if model.__name__ == "Suite" and isinstance(data, dict):
        for key in ("schema_version", "fallback", "step_wait_sec"):
            if key in data:
                return [
                    problem(
                        data,
                        path,
                        [key],
                        "legacy.suite",
                        "Legacy suite format. Remove schema_version, replace fallback with recovery "
                        f"and use timeout: 3s instead of step_wait_sec: 3. Migration guide: {guide}",
                    )
                ]
    found = {}
    for error in exc.errors(include_input=False, include_url=False):
        parts = list(error["loc"])
        code = "schema." + error["type"]
        message = error["msg"].removeprefix("Value error, ")
        if len(parts) >= 3 and parts[0] == "steps" and isinstance(parts[1], int):
            step = data["steps"][parts[1]]
            verbs = step.keys() & VERBS if isinstance(step, dict) else set()
            if len(verbs) != 1:
                pos = parts[1]
                parts = parts[:2]
                code = "step.verb"
                message = f"Step {pos + 1} must have exactly one verb."
                if isinstance(step, dict) and not verbs:
                    unknown = next((k for k in step if k != "intent"), None)
                    if isinstance(unknown, str):
                        parts.append(unknown)
                        message = f"Unknown action {unknown!r}. Choose a supported step verb."
            else:
                verb = next(iter(verbs))
                if model.__name__ == "Handler" and verb in {"include", "vision"}:
                    parts = [*parts[:2], verb]
                    code = "handler.invalid_action"
                    message = f"Handlers cannot use {verb}."
                else:
                    if parts[2] != verb.title() + "Step":
                        continue
                    del parts[2]
                    payload = step[verb]
                    if len(parts) > 3 and parts[2] == verb:
                        branch = parts[3]
                        if verb == "tap" and branch in ("Coordinate", "function-after[valid(), Tap]"):
                            if (branch == "Coordinate") != (isinstance(payload, dict) and "point" in payload):
                                continue
                            del parts[3]
                        elif verb == "include" and branch in ("Call", "constrained-str"):
                            if (branch == "Call") != isinstance(payload, dict):
                                continue
                            del parts[3]
                        elif verb == "type" and parts[3] == "into" and len(parts) > 4:
                            if str(parts[4]).startswith("literal["):
                                continue
                            del parts[4]
                    if (
                        verb == "expect"
                        and parts[2:] == ["expect"]
                        and isinstance(payload, dict)
                        and "for" in payload
                        and "timeout" in payload
                        and len(
                            payload.keys()
                            & {"visible", "hidden", "app", "all", "any", "audio", "layout", "min_elements"}
                        )
                        == 1
                    ):
                        parts.append("for")
        if error["type"] == "extra_forbidden" and parts and code.startswith("schema."):
            key = str(parts[-1])
            guess = get_close_matches(key, KEYS, 1)
            message = f"Unknown field {key!r}."
            if guess and guess[0] != key:
                message += f" Did you mean {guess[0]!r}?"
        if code == "schema.missing" and parts:
            message = f"Specify {parts[-1]!r}."
        if parts and code.startswith("schema."):
            key = parts[-1]
            if key in ("timeout", "for") and code in {"schema.string_pattern_mismatch", "schema.string_type"}:
                message = f"Use a duration such as 5s or 500ms for {key}."
            elif key == "secret" and code == "schema.string_pattern_mismatch":
                message = "Enter an environment variable name, such as TEST_PASSWORD."
            elif code in {"schema.string_too_short", "schema.string_pattern_mismatch"}:
                message = f"Enter a valid value for {key!r}."
            elif code == "schema.literal_error":
                message = f"{str(key).capitalize()} · {message}"
            elif key == "steps" and code == "schema.too_short":
                message = "Add at least one step."
        found.setdefault(tuple(parts), problem(data, path, parts, code, message))
    return list(found.values()) or [
        problem(data, path, [], "schema.invalid", "Check the document structure.")
    ]
