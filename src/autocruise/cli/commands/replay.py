"""Run scenarios and suites or replay recorded traces."""

import json
from itertools import groupby
from pathlib import Path

from autocruise.ai.registry import credentials
from autocruise.cli import targets
from autocruise.cli.common import connection, execution_options
from autocruise.cli.output import Output
from autocruise.execution.interruptions import preflight
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.runner import Runner, RunRequest
from autocruise.scenarios.models import Scenario
from autocruise.scenarios.spec import seconds

RECOVERY = {"none": "none", "local": "s1", "hybrid": "hybrid"}


def register(sub, cfg):
    run = sub.add_parser(
        "run",
        usage="%(prog)s [paths ...] [options]",
        description="Run scenarios, directories or suites. Without paths, run the project's scenarios.",
    )
    run.add_argument("paths", nargs="*", type=Path, help="Scenario, suite or directory")
    run.add_argument(
        "--var",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Override a scenario variable (repeatable)",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and preview expanded scenarios without connecting to a device or AI provider.",
    )
    run.add_argument("--strict-locators", action="store_true", help="Reject coordinate taps outside canvases")
    run.add_argument("--retries", type=int, help="Retry eligible failures up to this many times")
    replay = sub.add_parser(
        "replay",
        usage="%(prog)s <trace> ... [options]",
        description="Replay recorded traces. To execute a scenario, use autocruise run.",
    )
    replay.add_argument("paths", nargs="+", type=Path, help="JSONL traces or run directories")
    for parser in (run, replay):
        parser.add_argument(
            "--recovery", choices=RECOVERY, help="Recovery policy (default: none unless configured)"
        )
        parser.add_argument(
            "--ai-assert",
            choices=("off", "on", "diff"),
            help="Visual checks (default: off unless configured)",
        )
        parser.add_argument(
            "--read-only", action="store_true", help="Block typing and taps matching denied words"
        )
        parser.add_argument("--step-wait", type=float, help="Default wait in seconds (built-in: 5)")
        parser.add_argument(
            "--triage", action="store_true", help="Ask the configured provider to explain failures"
        )
        for name in ("recovery", "retry", "skipped-checks", "unreviewed-checks"):
            parser.add_argument(
                f"--fail-on-{name}", action="store_true", help=f"Reject runs with {name.replace('-', ' ')}"
            )
        advanced = execution_options(parser, cfg)
        advanced.add_argument("--max-recovery-steps", type=int, help="Maximum recovery actions per step")
        advanced.add_argument(
            "--min-anchor-overlap", type=float, default=0.5, help="Minimum screen anchor overlap"
        )
        parser.set_defaults(handler=execute, var=[], strict_locators=False, retries=None)


def _prepare(args, target, variables):
    suite = target.suite
    options = {
        "min_anchor_overlap": args.min_anchor_overlap,
        "theta_done": args.theta_done,
        "theta_action": args.theta_action,
        "strict_locators": args.strict_locators or bool(suite and suite.strict_locators),
    }
    if args.max_recovery_steps is not None:
        options["limits"] = {"max_steps": args.max_recovery_steps}
    options["quality"] = {
        key: True for key, value in vars(args).items() if key.startswith("fail_on_") and value
    }
    recovery = args.recovery or (suite.recovery if suite else None)
    if recovery:
        options["fallback"] = RECOVERY[recovery]
    if args.step_wait is not None:
        options["step_wait_sec"] = args.step_wait
    elif suite and suite.timeout:
        options["step_wait_sec"] = seconds(suite.timeout)
    if args.read_only:
        options["read_only"] = True
    ai = args.ai_assert or (suite.ai_assert if suite else None)
    if ai:
        options["ai_assert"] = ai
    profile = args.profile or (suite.profile if suite else None)
    runner = Runner.from_project(
        Path.cwd(), connection(args), profile=profile, policy=ReplayConfig(**options)
    )
    for providers in runner.routes(triage=args.triage).values():
        for _, provider in providers:
            credentials(provider)
    if isinstance(target.source, Scenario):
        preflight(target.source, runner.policy, args.triage)
    retries = next(
        v for v in (args.retries, suite.retries if suite else None, runner.project.retries) if v is not None
    )
    traces = args.trace_dir
    if traces is None and runner.project.demo:
        traces = Path(runner.project.runs_dir)
    request = RunRequest(target.source, target.name, variables, traces, retries)
    return runner, request


def _preview(target, runner, request, triage):
    # Construct an allowlist. Steps may contain secrets, typed text and deep links.
    scenario = request.source
    policy = runner.policy
    app = runner.connection.app or scenario.app or runner.project.app
    setup = ["activate"] if app else []
    if scenario.setup:
        if scenario.setup.relaunch:
            if not app:
                raise ValueError(f"{target.path}: relaunch requires an app ID.")
            setup = ["relaunch"]
        if scenario.setup.open_url:
            setup.append("open_url")
    steps = []
    for step in scenario.steps:
        verb = {"assert": "expect", "ai_assert": "vision", "tap_xy": "tap"}.get(step.action, step.action)
        origin = Path(step.origin)
        if origin.is_relative_to(Path.cwd()):
            origin = origin.relative_to(Path.cwd())
        where = f"{origin} step {step.position + 1}"
        if policy.read_only and step.action == "type":
            raise ValueError(f"{where}: typing is blocked by the read-only policy.")
        if policy.strict_locators and step.action == "tap_xy" and step.tap_xy_reason != "canvas":
            raise ValueError(f"{where}: coordinate tap blocked by strict locators.")
        steps.append(
            {
                "action": verb,
                "source": str(origin),
                "step": step.position + 1,
                "timeout_sec": seconds(step.timeout) if step.timeout else policy.step_wait_sec,
            }
        )
    return {
        "path": str(target.path),
        "name": request.name,
        "suite": target.suite.name if target.suite else None,
        "profile": runner.project.profile,
        "app": app,
        "platform": scenario.platform or None,
        "serial": runner.connection.serial or runner.project.serial,
        "demo": runner.project.demo,
        "setup": setup,
        "handlers": [h.name for h in scenario.active_handlers],
        "read_only": policy.read_only,
        "strict_locators": policy.strict_locators,
        "retries": request.retries,
        "recovery": {"s1": "local"}.get(policy.fallback, policy.fallback),
        "ai_assert": policy.ai_assert,
        "triage": triage,
        "quality": policy.quality.model_dump(),
        "steps": steps,
    }


def _dry_run(args, items, plans):
    if args.report or args.junit or args.trace_dir:
        raise ValueError("Use --dry-run --json for a plan. Reports, JUnit and traces require execution.")
    previews = [
        _preview(target, runner, request, args.triage)
        for target, (runner, request) in zip(items, plans, strict=True)
    ]
    if args.json:
        print(json.dumps({"status": "planned", "scenarios": previews}, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print(
            f"Dry run · {len(previews)} {'scenario' if len(previews) == 1 else 'scenarios'} · no device or AI connections"
        )
        for plan in previews:
            print(f"\n{plan['path']} · {plan['name']}")
            print(
                f"  Profile {plan['profile']} · App {plan['app'] or 'current'} · Device {plan['serial'] or 'auto'}"
            )
            print(
                f"  Recovery {plan['recovery']} · AI checks {plan['ai_assert']} · Triage {plan['triage']}\n  Retries {plan['retries']} · Read-only {plan['read_only']} · Strict locators {plan['strict_locators']}"
            )
            for key in ("setup", "handlers"):
                if plan[key]:
                    print(f"  {key.title()}  {', '.join(plan[key])}")
            for n, step in enumerate(plan["steps"], 1):
                print(
                    f"  {n:02d}  {step['action']:<12} {step['source']} step {step['step']} · {step['timeout_sec']:g}s"
                )
    return 0


def execute(args):
    variables = {}
    for pair in args.var:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise ValueError("Expected --var KEY=VALUE.")
        variables[key] = value
    if args.retries is not None and args.retries < 0:
        raise ValueError("--retries must be non-negative.")
    items = (
        targets.scenarios(args.paths, args.profile, variables)
        if args.command == "run"
        else targets.traces(args.paths)
    )
    plans = [_prepare(args, item, variables) for item in items]
    if args.command == "run" and args.dry_run:
        return _dry_run(args, items, plans)
    output = Output(args)

    def observe(event):
        if event.trace:
            output.step(event.trace)

    def session_key(plan):
        runner, request = plan
        app = request.source.app if isinstance(request.source, Scenario) else None
        return runner.project, runner.policy, runner.connection, app

    for key, batch in groupby(plans, key=session_key):
        _, policy, _, app = key
        group = list(batch)
        runner = group[0][0]
        recovery = {"s1": "local", "s2": "action"}.get(policy.fallback, policy.fallback)
        output.info(
            f"\n  Profile  {runner.project.profile}    Recovery  {recovery}    AI checks  {policy.ai_assert}    Triage  {'on' if args.triage else 'off'}"
        )
        for role, items in runner.routes(triage=args.triage).items():
            if items:
                output.info(f"  {role}  " + " → ".join(f"{name} ({p.model})" for name, p in items))
        with runner.replay_session(app=app, triage=args.triage) as session:
            output.info(f"  Device  {session.device.model or session.device.serial}\n")
            for _, request in group:
                result = runner.run(request, session, on_event=observe, on_retry=output.retry)
                output.add(request.name, result)
                if result.triage:
                    tri = result.triage
                    output.triage[result.run_id] = tri
                    output.info(
                        f"    Triage failed: {tri['error']}"
                        if "error" in tri
                        else f"    {tri['summary']}  {tri['next_action']}"
                    )
    return output.finish()
