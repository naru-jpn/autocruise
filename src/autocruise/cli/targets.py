"""Discover and validate every target before opening a device session."""

import shlex
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from autocruise.core.models import TraceStep
from autocruise.evidence.store import load_trace_steps, resolve_trace_files
from autocruise.project.config import load_config
from autocruise.scenarios.compiler import replayable_steps
from autocruise.scenarios.diagnostics import Diagnostic, InvalidDocument
from autocruise.scenarios.documents import read, validate
from autocruise.scenarios.loader import load_scenario
from autocruise.scenarios.models import Scenario
from autocruise.scenarios.suite import Suite, resolve_suite_scenarios

EXTENSIONS = {".yaml", ".yml", ".json"}


@dataclass
class Target:
    path: Path
    source: Scenario | list[TraceStep]
    suite: Suite | None = None

    @property
    def name(self):
        if isinstance(self.source, Scenario):
            return self.source.name
        return self.path.parent.resolve().name if self.path.name == "trace.jsonl" else self.path.stem


def _document(path):
    if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
        raise ValueError("Expected a YAML or JSON file.")
    data = read(path)
    if not isinstance(data, dict) or ("steps" in data) == ("scenarios" in data):
        raise ValueError("Expected exactly one of 'steps' or 'scenarios'.")
    return data


@contextmanager
def _diagnose(path, errors):
    """Collect independent lint failures. Execution always fails before opening a session."""
    try:
        yield
    except InvalidDocument as exc:
        if errors is None:
            raise
        errors.extend(exc.issues)
    except (ValueError, OSError) as exc:
        if isinstance(exc, ValidationError):
            error = exc.errors(include_input=False, include_url=False)[0]
            location = ".".join(map(str, error["loc"]))
            message = f"{location}: {error['msg']}"
        else:
            message = str(exc).removeprefix(f"{path}: ")
        if errors is None:
            raise ValueError(f"{path}: {message}") from exc
        errors.append(Diagnostic(path=str(path), code="load.error", message=message))


def _expand(path, config, profile, variables, errors):
    data = _document(path)
    if "steps" in data:
        yield Target(path, load_scenario(path, data=data, profile=profile, variables=variables))
        return
    suite = validate(Suite, data, path)
    base = path.parent
    if base.resolve() == Path(config.suites_dir).resolve():
        base = Path.cwd()
    elif base.name == "suites":
        base = base.parent
    unmatched = [] if errors is not None else None
    files = resolve_suite_scenarios(suite, base_dir=base, unmatched=unmatched)
    for pattern in unmatched or []:
        errors.append(
            Diagnostic(path=str(path), code="suite.unmatched", message=f"No scenarios matched {pattern!r}")
        )
    for file in files:
        with _diagnose(file, errors):
            source = load_scenario(
                file, profile=profile or suite.profile, variables=variables, suite_handlers=suite.handlers
            )
            yield Target(file, source, suite)


def _files(path, explicit):
    if path.suffix.lower() == ".jsonl" or (path / "trace.jsonl").is_file():
        raise ValueError(f"Use autocruise replay {shlex.quote(str(path))} for a trace.")
    if not path.exists() and explicit:
        hint = (
            f"\nFor a natural language goal, use autocruise explore {shlex.quote(str(path))}"
            if not path.suffix
            else ""
        )
        raise ValueError(f"Expected a scenario or suite path. Cannot find {path}.{hint}")
    files = [path] if path.is_file() else []
    if path.is_dir():
        files = sorted(f for f in path.rglob("*") if f.is_file() and f.suffix.lower() in EXTENSIONS)
    if not files:
        raise ValueError(f"No scenarios found in {path}. Add a scenario or run autocruise run <file.yaml>.")
    return files


def scenarios(
    paths: list[Path], profile=None, variables=None, *, errors: list[Diagnostic] | None = None
) -> list[Target]:
    config = load_config(profile=profile)
    items = []
    for path in paths or [Path(config.scenarios_dir)]:
        files = []
        with _diagnose(path, errors):
            files = _files(path, bool(paths))
        for file in files:
            with _diagnose(file, errors):
                items.extend(_expand(file, config, profile, variables, errors))
    return items


def traces(paths: list[Path]) -> list[Target]:
    items = []
    for path in paths:
        files = resolve_trace_files([path])
        if not files:
            raise ValueError(f"No traces found at {path}. Supply a JSONL file or run directory.")
        for file in files:
            if file.suffix.lower() != ".jsonl":
                raise ValueError(
                    f"Expected a JSONL trace. For scenarios use autocruise run {shlex.quote(str(file))}"
                )
            steps = load_trace_steps(file)
            if not steps:
                raise ValueError(f"Empty trace: {file}")
            items.append(Target(file, replayable_steps(steps)))
    return items
