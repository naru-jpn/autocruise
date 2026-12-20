from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from autocruise.cli.targets import scenarios
from autocruise.evidence.store import resolve_trace_files
from autocruise.project.config import AutocruiseConfig, load_config
from autocruise.reporting.analysis import (
    build_missing_id_report_from_scenario,
    build_missing_id_report_from_traces,
    write_missing_id_report,
)
from autocruise.scenarios.compiler import compile_traces_to_scenario
from autocruise.scenarios.lint import lint_scenario
from autocruise.scenarios.loader import load_scenario, save_scenario


def register(sub, cfg: AutocruiseConfig) -> None:
    # `autocruise compile`
    p_cmp = sub.add_parser(
        "compile",
        description="Compile recorded trace.jsonl files into a clean declarative scenario.yaml",
    )
    p_cmp.add_argument(
        "traces",
        nargs="+",
        type=Path,
        help="trace.jsonl files or run directories to compile in order",
    )
    p_cmp.add_argument(
        "-o",
        "--out",
        required=True,
        type=Path,
        help="Output scenario path (.yaml, .yml, or .json)",
    )
    p_cmp.add_argument("--name", default=None, help="Scenario name")
    p_cmp.add_argument("--app", default=None, help="Override target app bundle/package ID")

    p_cmp.set_defaults(handler=_cmd_compile)
    # `autocruise lint`
    p_lint = sub.add_parser(
        "lint",
        description="Check files or directories for fragile locators. Defaults to all project scenarios.",
    )
    p_lint.add_argument(
        "scenarios",
        nargs="*",
        type=Path,
        help="Scenario files (.yaml/.yml/.json) to check",
    )
    p_lint.add_argument(
        "--strict",
        action="store_true",
        help="Exit with status 1 for warnings or weak locators",
    )

    p_lint.add_argument("--json", action="store_true", help="Print all errors and locator reports as JSON.")
    p_lint.set_defaults(handler=_cmd_lint)
    # `autocruise report`
    report = sub.add_parser("report", description="Generate diagnostic reports.")
    kinds = report.add_subparsers(required=True)
    p_rep = kinds.add_parser("missing-ids", help="Find controls missing accessibility IDs")
    p_rep.add_argument(
        "target",
        type=Path,
        help="Scenario file (.yaml/.yml/.json) or run directory / trace.jsonl",
    )
    p_rep.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path("reports/missing_ids.html"),
        help="Output report path (.html, .md, or .json; default: reports/missing_ids.html)",
    )
    p_rep.add_argument(
        "--format",
        choices=("html", "md", "json"),
        default=None,
        help="Explicit output format (default: inferred from --out extension)",
    )
    p_rep.add_argument(
        "--runs-dir",
        type=Path,
        default=None,
        help="Runs directory used to attach screenshots to scenario steps (default: project runs directory)",
    )
    p_rep.add_argument(
        "--weak-only",
        action="store_true",
        help="Include only critical coordinate-dependent steps (omit text-only taps)",
    )

    p_rep.set_defaults(handler=_cmd_report)


def _cmd_compile(args: argparse.Namespace) -> int:
    trace_files = resolve_trace_files(args.traces)
    if not trace_files:
        print("No trace.jsonl files found.", file=sys.stderr)
        return 1
    scenario = compile_traces_to_scenario(trace_files, name=args.name, app=args.app)
    save_scenario(scenario, args.out)
    for warning in lint_scenario(scenario).warnings:
        print(f"  [WARNING] {warning}", file=sys.stderr)
    print(f"Compiled {len(trace_files)} trace(s) ({len(scenario.steps)} steps) -> {args.out}")
    return 0


def _cmd_lint(args: argparse.Namespace) -> int:
    errors = []
    reports = []
    any_weak = False
    for item in scenarios(args.scenarios, errors=errors):
        path, sc = item.path, item.source
        report = lint_scenario(sc)
        any_weak |= report.has_weak or bool(report.warnings)
        if args.json:
            reports.append({"path": str(path), **report.model_dump()})
            continue
        print(
            f"{path}: strong={report.strong} medium={report.medium} weak={report.weak}"
            + (" [strict_locators]" if sc.strict_locators else "")
        )
        for warning in report.warnings:
            print(f"  [WARNING] {warning}")
        for st in report.steps:
            if st.health == "weak":
                intent = sc.steps[st.index].intent
                print(f"  [WEAK] step #{st.index + 1:02d} ({st.action}) {intent}: {st.message}")
    ok = not errors and not (args.strict and any_weak)
    if args.json:
        print(
            json.dumps(
                {"ok": ok, "errors": [e.model_dump(exclude_none=True) for e in errors], "reports": reports},
                ensure_ascii=False,
            )
        )
    else:
        for error in errors:
            location = f":{error.line}:{error.column or 1}" if error.line else ""
            field = ".".join(map(str, error.field))
            suffix = f" {field}" if field else ""
            print(f"Error: {error.path}{location}{suffix}: {error.message}", file=sys.stderr)
    return int(not ok)


def _cmd_report(args: argparse.Namespace) -> int:
    target: Path = args.target
    args.runs_dir = args.runs_dir or Path(load_config().runs_dir)
    if target.is_file() and target.suffix.lower() in (".yaml", ".yml", ".json"):
        sc = load_scenario(target)
        report = build_missing_id_report_from_scenario(
            sc,
            runs_dir=args.runs_dir,
            weak_only=args.weak_only,
        )
    else:
        trace_files = resolve_trace_files([target])
        if not trace_files:
            print(f"No scenario or trace.jsonl found at {target}", file=sys.stderr)
            return 1
        report = build_missing_id_report_from_traces(
            trace_files,
            name=target.stem,
            runs_dir=args.runs_dir,
            weak_only=args.weak_only,
        )
    out = write_missing_id_report(report, args.out, fmt=args.format)
    print(
        f"Missing-ID report written to {out} "
        f"(critical={report.critical_count}, recommended={report.recommended_count})"
    )
    return 0
