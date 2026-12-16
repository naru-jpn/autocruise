"""Validate files, bind lexical flow inputs and lower verbs to execution steps."""

from pathlib import Path
from typing import Any

from autocruise.project.config import load_config
from autocruise.scenarios import documents, spec
from autocruise.scenarios.models import Locator, Scenario, ScenarioSetup, ScenarioStep, _substitute_vars


def dump(model):
    return model.model_dump(by_alias=True, exclude_none=True, exclude_unset=True)


def bind(value, scope):
    if isinstance(value, str):
        return _substitute_vars(value, scope)
    if isinstance(value, list):
        return [bind(v, scope) for v in value]
    if isinstance(value, dict):
        return {k: bind(v, scope) for k, v in value.items()}
    return value


def _locator(data):
    values = dict(data)
    values.pop("timeout", None)
    return Locator(nth=values.pop("index", None), **values)


def lower(step, origin="", position=0):
    data = dump(step)
    attrs = {"origin": str(origin), "position": position, "intent": data.pop("intent", "")}
    verb, value = next(iter(data.items()))
    if isinstance(value, dict):
        attrs["timeout"] = value.get("timeout")
    if verb == "tap":
        if "point" in value:
            return ScenarioStep(action="tap_xy", **value["point"], tap_xy_reason=value["reason"], **attrs)
        attrs["at"] = value.pop("at", None)
        attrs["locator"] = _locator(value)
    elif verb == "type":
        attrs.update(text=value.get("text"), secret=value.get("secret"))
        if value["into"] != "focused":
            attrs["locator"] = _locator(value["into"])
    elif verb == "swipe":
        attrs["swipe"] = {
            "start": value["from"],
            "end": value["to"],
            "duration_ms": round(spec.seconds(value["duration"]) * 1000),
        }
    elif verb == "scroll":
        verb = "scroll_" + value
    elif verb == "expect":
        verb = "assert"
        attrs["condition"] = step.expect
    elif verb == "vision":
        verb = "ai_assert"
        attrs["prompt"] = value["prompt"]
    elif verb == "include":
        attrs["include"] = value if isinstance(value, str) else value["flow"]
        if isinstance(value, dict):
            attrs["arguments"] = value["with"]
    return ScenarioStep(action=verb, **attrs)


def project_root(path):
    for parent in path.resolve().parents:
        if (parent / "autocruise.toml").is_file():
            return parent
    return path.parent.parent if path.parent.name in ("scenarios", "flows", "handlers") else path.parent


def reference(folder, name):
    paths = [(folder / (name + ext)).resolve() for ext in (".yaml", ".yml", ".json")]
    found = [p for p in paths if p.is_relative_to(folder.resolve()) and p.is_file()]
    if len(found) != 1:
        raise ValueError(f"Expected exactly one definition of {name!r} under {folder}.")
    return found[0]


def handlers(folder, names, definitions=None):
    result = []
    for name in names:
        file = reference(folder, name)
        handler = (
            definitions[file]
            if definitions is not None
            else documents.validate(spec.Handler, documents.read(file), file)
        )
        if any(h.name == handler.name for h in result):
            raise ValueError(f"Duplicate handler name: {handler.name}")
        bind(dump(handler), {})
        result.append(handler)
    return result


def _expand(steps, path, scope, folder, seen, parent=None, definitions=None):
    if len(seen) > 24:
        raise ValueError("Flow nesting exceeds 24 levels.")
    for pos, step in enumerate(steps):
        try:
            bound = type(step).model_validate(bind(dump(step), scope))
            op = lower(bound, path.as_posix(), pos)
            op.parent_position = pos if parent is None else parent
            if op.action != "include":
                yield op
                continue
            child = reference(folder, op.include)
            if child in seen:
                raise ValueError(f"Circular flow reference: {child.name}")
            flow = (
                definitions[child]
                if definitions is not None
                else documents.validate(spec.Flow, documents.read(child), child)
            )
            extra = op.arguments.keys() - flow.inputs.keys()
            if extra:
                raise ValueError(f"Unknown flow inputs: {sorted(extra)}")
            local = {}
            for key, field in flow.inputs.items():
                if field.required and key not in op.arguments:
                    raise ValueError(f"Missing input {key!r} for {op.include}")
                local[key] = op.arguments.get(key, field.default or "")
            yield from _expand(
                flow.steps, child, local, folder, seen | {child}, op.parent_position, definitions
            )
        except ValueError as exc:
            raise ValueError(f"{path.name} step {pos + 1}: {exc}") from exc


def load_scenario(
    path: Path,
    *,
    expand=True,
    variables=None,
    profile=None,
    suite_handlers=None,
    root=None,
    data=None,
    config=None,
    definitions=None,
) -> Scenario:
    path = Path(path)
    doc = (
        definitions[path]
        if definitions is not None
        else documents.validate(spec.ScenarioFile, documents.read(path) if data is None else data, path)
    )
    root = root or project_root(path)
    config = config or load_config(root / "autocruise.toml", profile=profile)
    names = (
        doc.handlers
        if doc.handlers is not None
        else suite_handlers
        if suite_handlers is not None
        else config.handlers
    )
    scope = {**doc.vars, **(variables or {})}
    if expand:
        steps = list(
            _expand(
                doc.steps, path, scope, root / config.flows_dir, {path.resolve()}, definitions=definitions
            )
        )
    else:
        steps = [lower(step, path.as_posix(), pos) for pos, step in enumerate(doc.steps)]
    setup = dump(doc.setup) if doc.setup else {}
    if expand:
        setup = bind(setup, scope)
    return Scenario(
        name=doc.name,
        app=doc.app or "",
        platform=doc.platform or "",
        vars=doc.vars,
        handlers=doc.handlers,
        active_handlers=handlers(root / config.handlers_dir, names, definitions) if expand else [],
        authored=True,
        steps=steps,
        setup=ScenarioSetup(**setup) if doc.setup else None,
    )


def condition_data(exp):
    if exp is None:
        raise ValueError("Add an expectation before saving.")
    terms = []
    if exp.app:
        terms.append({"app": exp.app})
    if exp.min_elements:
        terms.append({"min_elements": exp.min_elements})
    for key, field in (("id", "id"), ("text", "contains")):
        for mode in ("all", "any", "not"):
            items = [
                {"hidden" if mode == "not" else "visible": {field: v}} for v in getattr(exp, f"{mode}_{key}")
            ]
            if mode == "any" and len(items) > 1:
                terms.append({"any": items})
            else:
                terms.extend(items)
    if exp.audio_check:
        values = exp.audio_check.model_dump(exclude_none=True)
        if "expect_active" in values:
            values["active"] = values.pop("expect_active")
        terms.append({"audio": values})
    if exp.layout_check:
        l = exp.layout_check
        terms.append(
            {
                "layout": {
                    "not_blank": l.detect_blank_screen,
                    "no_overlap": l.detect_overlap,
                    "no_offscreen": l.detect_offscreen,
                    "max_overlap_ratio": l.max_overlap_ratio,
                }
            }
        )
    if not terms:
        raise ValueError("Empty expectation.")
    return terms[0] if len(terms) == 1 else {"all": terms}


def public_step(st):
    verb = st.action
    value: Any = {}
    if verb == "tap":
        value = dump(st.locator.target()) if st.locator else {}
        if st.at is not None:
            value["at"] = dump(st.at)
    elif verb == "tap_xy":
        verb = "tap"
        value = {"point": {"x": st.x, "y": st.y}, "reason": st.tap_xy_reason or "missing_id"}
    elif verb == "type":
        value = {"into": dump(st.locator.target()) if st.locator else "focused"}
        if st.secret:
            value["secret"] = st.secret
        else:
            value["text"] = st.text
    elif verb == "swipe":
        value = {
            "from": dump(st.swipe.start),
            "to": dump(st.swipe.end),
            "duration": f"{st.swipe.duration_ms}ms",
        }
    elif verb.startswith("scroll_"):
        value = verb[7:]
        verb = "scroll"
    elif verb == "include":
        value = {"flow": st.include, "with": st.arguments} if st.arguments else st.include
    elif verb == "ai_assert":
        verb = "vision"
        value = {"prompt": st.prompt}
    elif verb in ("assert", "wait_for"):
        verb = "expect"
        value = dump(st.condition) if st.condition else condition_data(st.expect)
        if st.action == "wait_for":
            value["timeout"] = f"{st.timeout_sec:g}s"
    if st.timeout and isinstance(value, dict):
        value["timeout"] = st.timeout
    result = {verb: value}
    if st.intent:
        result["intent"] = st.intent
    return result


def scenario_data(sc):
    data = {"name": sc.name}
    for key in ("app", "platform", "vars", "handlers"):
        if getattr(sc, key) or (key == "handlers" and sc.handlers == []):
            data[key] = getattr(sc, key)
    if sc.setup:
        data["setup"] = sc.setup.model_dump(exclude_defaults=True)
    data["steps"] = []
    for step in sc.steps:
        data["steps"].append(public_step(step))
        if step.expect and step.action not in ("assert", "wait_for"):
            data["steps"].append({"expect": condition_data(step.expect)})
    return data


def save_scenario(scenario: Scenario, path: Path):
    data = scenario_data(scenario)
    documents.validate(spec.ScenarioFile, data, path)
    documents.write(path, data)
