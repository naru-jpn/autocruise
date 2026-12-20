"""Discover and validate every target before opening a device session."""

import shlex
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from autocruise.core.models import TraceStep
from autocruise.evidence.store import load_trace_steps, resolve_trace_files
from autocruise.project.config import load_config
from autocruise.scenarios.compiler import replayable_steps
from autocruise.scenarios.diagnostics import InvalidDocument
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


def _expand(path, config, profile, variables):
    data = _document(path)
    if "steps" in data:
        return [Target(path, load_scenario(path, data=data, profile=profile, variables=variables))]
    suite = validate(Suite, data, path)
    base = path.parent
    if base.resolve() == Path(config.suites_dir).resolve():
        base = Path.cwd()
    elif base.name == "suites":
        base = base.parent
    files = resolve_suite_scenarios(suite, base_dir=base)
    if not files:
        raise ValueError(f"{path}: no matching scenarios. Check the 'scenarios' patterns.")
    return [
        Target(
            file,
            load_scenario(
                file, profile=profile or suite.profile, variables=variables, suite_handlers=suite.handlers
            ),
            suite,
        )
        for file in files
    ]


def scenarios(paths: list[Path], profile=None, variables=None) -> list[Target]:
    config = load_config(profile=profile)
    items = []
    for path in paths or [Path(config.scenarios_dir)]:
        if path.suffix.lower() == ".jsonl" or (path / "trace.jsonl").is_file():
            raise ValueError(f"Use autocruise replay {shlex.quote(str(path))} for a trace.")
        if not path.exists() and paths:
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
            raise ValueError(
                f"No scenarios found in {path}. Add a scenario or run autocruise run <file.yaml>."
            )
        for file in files:
            try:
                items.extend(_expand(file, config, profile, variables))
            except InvalidDocument:
                raise
            except ValidationError as exc:
                error = exc.errors(include_input=False, include_url=False)[0]
                location = ".".join(map(str, error["loc"]))
                raise ValueError(f"{file}: {location}: {error['msg']}") from exc
            except (ValueError, OSError) as exc:
                raise ValueError(f"{file}: {exc}") from exc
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
