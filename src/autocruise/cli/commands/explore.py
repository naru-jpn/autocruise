"""Explore a natural-language goal with local or remote AI."""

from pathlib import Path

from autocruise.ai.router import RouterConfig
from autocruise.cli.common import connection, execution_options
from autocruise.cli.output import Output
from autocruise.execution.runner import Runner

MODES = {"local": "s1-only", "remote": "s2-only", "hybrid": "hybrid"}


def register(sub, cfg):
    parser = sub.add_parser(
        "explore",
        usage="%(prog)s <goal> [options]",
        description="Explore an app with AI. Hybrid and remote modes can send screen data to a provider.",
    )
    parser.add_argument("goal", help="Natural language goal")
    parser.add_argument("--mode", choices=MODES, help="AI routing (default: configured route or local weigh)")
    parser.add_argument("--grid", nargs="?", const=1, type=int, default=0, help="Overlay a coordinate grid")
    parser.add_argument("--max-steps", type=int, default=30, help="Maximum actions (default: 30)")
    parser.add_argument("--run-id", help="Directory name for this run")
    advanced = execution_options(parser)
    advanced.add_argument("--stuck-threshold", type=int, default=3, help="Repeated action limit")
    parser.set_defaults(handler=execute)


def execute(args):
    runner = Runner.from_project(Path.cwd(), connection(args), profile=args.profile)
    mode = (
        args.mode
        or {"none": "local", "s1": "local", "s2": "remote", "hybrid": "hybrid"}[
            runner.project.ai.mode("exploration")
        ]
    )
    if (
        not args.mode
        and "exploration" in runner.project.ai.model_fields_set
        and not runner.project.ai.exploration
    ):
        raise ValueError("Exploration is disabled in this profile.")
    config = RouterConfig(
        mode=MODES[mode],
        theta_done=args.theta_done,
        theta_action=args.theta_action,
        max_steps=args.max_steps,
        stuck_threshold=args.stuck_threshold,
    )
    output = Output(args)
    output.info(f"  Explore  {mode}    Profile  {runner.project.profile}")

    result = runner.explore(
        args.goal,
        config,
        runs_dir=args.trace_dir or Path(runner.project.runs_dir),
        run_id=args.run_id,
        grid=True if args.grid == 1 else args.grid,
        on_step=output.step,
    )
    output.add(args.goal, result)
    return output.finish()
