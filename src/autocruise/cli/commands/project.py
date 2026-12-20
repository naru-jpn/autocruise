from __future__ import annotations

import argparse
from pathlib import Path

from autocruise.project.config import AutocruiseConfig, load_config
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

    p_init.add_argument(
        "--example", action="store_true", help="Add a smoke test for the app or current screen."
    )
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
    if args.example:
        from autocruise.scenarios.documents import codec

        config = load_config(root / "autocruise.toml")
        folder = (root / config.scenarios_dir).resolve()
        if not folder.is_relative_to(root):
            raise ValueError("The example must stay inside the project scenarios directory.")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "01-smoke.yaml"
        steps = [{"expect": {"min_elements": 1}}]
        if config.app:
            steps.insert(0, {"expect": {"app": config.app}})
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(
                    "# Replace the element count with a stable check such as { visible: { id: home } }.\n"
                )
                codec().dump({"name": "Check the first screen", "steps": steps}, stream)
            print(f"Created {path.relative_to(root)}")
        except FileExistsError:
            print(f"Kept existing {path.relative_to(root)}")
        if not config.app:
            print("Open the target app on the device before running this screen check.")
        print(f"Next: open {root} and run autocruise lint --strict, then autocruise run.")
    else:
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
