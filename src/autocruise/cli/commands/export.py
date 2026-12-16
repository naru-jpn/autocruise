from __future__ import annotations

import argparse
from pathlib import Path

from autocruise.learning.export import export_weigh_jsonl
from autocruise.project.config import AutocruiseConfig


def register(sub, cfg: AutocruiseConfig) -> None:
    # `autocruise export`
    export = sub.add_parser("export", description="Export recorded data.")
    kinds = export.add_subparsers(required=True)
    p_exp = kinds.add_parser("weigh", help="Convert runs to weigh training records")
    p_exp.add_argument(
        "runs",
        nargs="+",
        type=Path,
        help="Run directories or parent directories containing trace.jsonl",
    )
    p_exp.add_argument(
        "-o",
        "--out",
        required=True,
        type=Path,
        help="Output JSONL file path",
    )
    p_exp.add_argument(
        "--source-filter",
        choices=("all", "local", "remote"),
        default="all",
        help="Filter exported steps by decision source (default: all)",
    )
    p_exp.add_argument(
        "--only-succeeded",
        action="store_true",
        help="Export only runs whose meta.json reports succeeded=true",
    )
    p_exp.add_argument(
        "--include-errors",
        action="store_true",
        help="Include steps where rein action execution failed",
    )
    p_exp.add_argument(
        "--source-name",
        default=None,
        help="Override `source` field in exported JSONL records",
    )

    p_exp.set_defaults(handler=_cmd_export)


def _cmd_export(args: argparse.Namespace) -> int:
    count = export_weigh_jsonl(
        args.runs,
        args.out,
        source_filter={"local": "s1", "remote": "s2", "all": "all"}[args.source_filter],
        only_succeeded=args.only_succeeded,
        skip_errors=not args.include_errors,
        source_name=args.source_name,
    )
    print(f"Exported {count} records to {args.out}")
    return 0
