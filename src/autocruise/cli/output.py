"""Keep machine output independent of interactive progress."""

import json
import os
import sys
from pathlib import Path

from autocruise.core.models import RunResult, TraceStep
from autocruise.reporting.junit import write_junit_xml
from autocruise.reporting.summary import summarize
from autocruise.scenarios.models import Scenario


class Output:
    def __init__(self, args):
        self.args = args
        self.interactive = not (args.json or args.quiet)
        self.color = sys.stdout.isatty() and not args.no_color and "NO_COLOR" not in os.environ
        self.results: list[RunResult] = []
        self.triage = {}

    def info(self, line):
        if self.interactive:
            print(line, flush=True)

    def step(self, step: TraceStep):
        if self.args.verbose:
            d = step.decision
            error = f"  {step.action_error}" if step.action_error else ""
            print(
                f"  Step {step.step:02d}  {d.source.upper()}  {d.action.format_short()}  ({d.latency_ms:.0f}ms){error}",
                file=sys.stderr,
            )

    def retry(self, attempt, result):
        self.info(f"  Retrying {result.goal} after attempt {attempt} ({result.stop_reason})")

    def add(self, name, result, source=None):
        self.results.append(result)
        if self.args.json or (self.args.quiet and result.accepted):
            return
        symbol, color = {"passed": ("✓", 32), "recovered": ("~", 33), "failed": ("✗", 31)}[result.status]
        if self.color:
            symbol = f"\033[{color}m{symbol}\033[0m"
        suffix = "  recovered" if result.status == "recovered" else ""
        if result.attempts > 1:
            suffix += f"  {result.attempts} attempts"
        stream = sys.stderr if self.args.quiet else sys.stdout
        print(f"  {symbol} {name:<32} {result.duration_sec:.1f}s{suffix}", file=stream)
        for alias, usage in result.ai.providers.items():
            print(
                f"    AI  {alias}  {usage.model}  {usage.calls} calls  {usage.duration_ms:.0f}ms", file=stream
            )
        if result.verification.skipped:
            print(f"    Skipped checks  {result.verification.skipped}", file=stream)
        if not result.quality.passed:
            print("    Quality gate rejected  " + ", ".join(result.quality.violations), file=stream)
        if result.recovery.suggested_locator:
            print(f"    Review only, suggested locator  {result.recovery.suggested_locator}", file=stream)
        if result.review_steps:
            print(f"    Review generated expectations at steps {result.review_steps}", file=stream)
        if result.evidence_suppressed:
            print("    Evidence disabled for secret input", file=stream)
        for event in result.interruptions:
            print(f"    ↳ {event.name}  {event.duration_sec:.2f}s", file=stream)
        if not result.succeeded:
            if result.failed_source:
                print(f"    Source  {result.failed_source}", file=stream)
            if result.failed_step is not None:
                print(f"    Step {result.failed_step}  {result.failed_intent}", file=stream)
            if (
                result.failure
                and result.failure.code == "target_missing"
                and isinstance(source, Scenario)
                and result.failed_step
            ):
                locator = source.steps[result.failed_step - 1].locator
                print("    Could not find a matching element.", file=stream)
                if locator:
                    for key in ("id", "text", "contains", "role", "selector"):
                        if value := getattr(locator, key):
                            print(f"      {key}: {value}", file=stream)
            else:
                print(f"    {result.stop_reason.removeprefix('s0_deviation:')}", file=stream)
        if result.trace_path and Path(result.trace_path).is_file():
            print(f"    Trace  {result.trace_path}", file=stream)
            frame = Path(result.trace_path).parent / "frames" / f"{result.steps:04d}.jpg"
            if not result.succeeded and frame.is_file():
                print(f"    Screenshot  {frame}", file=stream)

    def finish(self):
        summary = summarize(self.results)
        if self.triage:
            summary["triage"] = self.triage
        if self.args.junit:
            write_junit_xml(self.results, self.args.junit)
        if self.args.report or self.args.json:
            text = json.dumps(summary, ensure_ascii=False, indent=2)
            if self.args.report:
                self.args.report.parent.mkdir(parents=True, exist_ok=True)
                self.args.report.write_text(text + "\n", encoding="utf-8")
            if self.args.json:
                print(text)
        count = sum(i.resolved for r in self.results for i in r.interruptions)
        if count:
            self.info(f"  Interruptions handled: {count}")
        statuses = [r.status for r in self.results]
        self.info(
            f"\n  {statuses.count('passed')} passed, {statuses.count('recovered')} recovered, {statuses.count('failed')} failed"
        )
        return 0 if summary["accepted"] else 1
