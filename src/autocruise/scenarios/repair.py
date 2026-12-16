"""Apply a reviewed tap correction without rewriting unrelated fields."""

from autocruise.scenarios import documents, spec
from autocruise.scenarios.loader import load_scenario


def repair_locator(path, index, trace):
    if trace.action_error or trace.decision.escalation_reason == "replay_recovery":
        raise ValueError("A recovery action cannot replace the original scenario target.")
    action = trace.decision.action
    if action.kind != "tap" or action.target is None or not 0 <= action.target < len(trace.elements):
        raise ValueError("Select a recorded tap with a valid target.")
    steps = load_scenario(path).steps
    if not 0 <= index < len(steps):
        raise ValueError("Scenario step not found.")
    step = steps[index]
    if step.origin != path.as_posix():
        raise ValueError("Edit the included flow directly.")
    if step.action != "tap":
        raise ValueError("Only tap locators can be repaired.")
    el = trace.elements[action.target]
    data = documents.read(path)
    target = data["steps"][step.position]["tap"]
    locator = {k: getattr(el, k) for k in ("id", "text", "role", "selector") if getattr(el, k)}
    if "at" in target:
        locator["at"] = target["at"]
    if "timeout" in target:
        locator["timeout"] = target["timeout"]
    data["steps"][step.position]["tap"] = locator
    documents.validate(spec.ScenarioFile, data, path)
    documents.write(path, data)
