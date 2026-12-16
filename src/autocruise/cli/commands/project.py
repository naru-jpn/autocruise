from __future__ import annotations

import argparse
from pathlib import Path

from autocruise.project.config import AutocruiseConfig
from autocruise.project.workspace import (
    init_project,
)
from autocruise.scenarios.spec import Flow, Handler, ScenarioFile
from autocruise.scenarios.suite import Suite


def register(sub, cfg: AutocruiseConfig) -> None:
    # `autocruise init`
    p_init = sub.add_parser(
        "init",
        description="Create an autocruise project with a manifest and a scenarios folder.",
    )
    p_init.add_argument(
        "dir", nargs="?", type=Path, default=Path("e2e"), help="Target project directory (default: e2e)"
    )
    p_init.add_argument("--name", default=None, help="Project name")
    p_init.add_argument("--app", default=None, help="Target app bundle/package ID")

    p_init.set_defaults(handler=_cmd_init)
    # `autocruise schema`
    p_sch = sub.add_parser(
        "schema",
        description="Output JSON Schema for scenarios, suites, flows or handlers",
    )
    p_sch.add_argument("--target", choices=("scenario", "suite", "flow", "handler"), default="scenario")
    p_sch.add_argument("-o", "--out", type=Path, default=None, help="Optional output file path")

    p_sch.set_defaults(handler=_cmd_schema)


def _cmd_init(args: argparse.Namespace) -> int:
    root = init_project(args.dir, name=args.name, app=args.app)
    print(f"Initialized autocruise project at {root}")
    print(f"Next: open {root} and run autocruise studio.")
    return 0


def _cmd_schema(args: argparse.Namespace) -> int:
    import json as _json

    model_cls = {"scenario": ScenarioFile, "suite": Suite, "flow": Flow, "handler": Handler}[args.target]
    schema_text = _json.dumps(model_cls.model_json_schema(), ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(schema_text, encoding="utf-8")
        print(f"Wrote {args.target} JSON Schema to {args.out}")
    else:
        print(schema_text, end="")
    return 0
