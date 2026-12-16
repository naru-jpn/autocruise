"""Unified filesystem store for `scenarios/` and `runs/` discovery and metadata."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from autocruise.core.models import RunResult, TraceStep

logger = logging.getLogger(__name__)


def safe_resolve(root: Path, rel: str) -> Path:
    """Resolve `rel` under `root`, raising `ValueError` if it escapes `root`."""
    root_res = root.resolve()
    target = (root_res / rel).resolve()
    if target != root_res and root_res not in target.parents:
        raise ValueError(f"Invalid relative path: {rel!r}")
    return target


def list_scenario_files(scenarios_dir: Path) -> list[Path]:
    """Return sorted `.yaml` / `.yml` / `.json` scenario files in `scenarios_dir`."""
    if not scenarios_dir.is_dir():
        return []
    files: list[Path] = []
    for ext in ("*.yaml", "*.yml", "*.json"):
        files.extend(scenarios_dir.glob(ext))
    return sorted(files)


def load_trace_steps(trace_path: Path) -> list[TraceStep]:
    """Read all `TraceStep` records from a `trace.jsonl` file."""
    steps: list[TraceStep] = []
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        steps.append(TraceStep.model_validate_json(line))
    return steps


def discover_run_dirs(paths: list[Path]) -> list[Path]:
    """Resolve run directories containing `trace.jsonl` from explicit dirs or parent dirs."""
    found: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        resolved = p.resolve()
        if (resolved / "trace.jsonl").is_file():
            if resolved not in seen:
                seen.add(resolved)
                found.append(resolved)
        elif resolved.is_dir():
            for trace_file in sorted(resolved.rglob("trace.jsonl")):
                parent = trace_file.parent.resolve()
                if parent not in seen:
                    seen.add(parent)
                    found.append(parent)
    return found


def resolve_trace_files(paths: list[Path]) -> list[Path]:
    """Expand explicit `trace.jsonl` files or run directories into an ordered list of trace files."""
    files: list[Path] = []
    for p in paths:
        if p.is_file():
            files.append(p)
        elif (p / "trace.jsonl").is_file():
            files.append(p / "trace.jsonl")
        elif p.is_dir():
            files.extend(sorted(p.rglob("trace.jsonl")))
    return files


def discover_run_entries(runs_dir: Path) -> list[dict[str, Any]]:
    """Return newest-first summary dicts for every run under `runs_dir`."""
    if not runs_dir.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    for trace_file in sorted(
        runs_dir.rglob("trace.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        entry = summarize_trace(runs_dir, trace_file)
        if entry is not None:
            entries.append(entry)
    return entries


def summarize_trace(runs_dir: Path, trace_file: Path) -> dict[str, Any] | None:
    """Read metadata for a single run, falling back to a legacy trace."""
    run_dir = trace_file.parent
    rel = run_dir.relative_to(runs_dir).as_posix()
    meta_path = run_dir / "meta.json"
    if meta_path.is_file():
        try:
            meta = RunResult.model_validate_json(meta_path.read_text(encoding="utf-8"))
            status = meta.status
            return {
                "rel_path": rel,
                "run_id": meta.run_id,
                "goal": meta.goal,
                "mode": meta.mode,
                "succeeded": meta.succeeded,
                "status": status,
                "stop_reason": meta.stop_reason,
                "steps": meta.steps,
                "s0_steps": meta.s0_steps,
                "s1_steps": meta.s1_steps,
                "s2_steps": meta.s2_steps,
                "ai": meta.ai.model_dump(),
                "attempts": meta.attempts,
                "quality": meta.quality.model_dump(),
                "verification": meta.verification.model_dump(),
                "recovery": meta.recovery.model_dump(),
                "metrics": meta.metrics.model_dump(),
                "failure": meta.failure.model_dump(mode="json") if meta.failure else None,
                "mtime": trace_file.stat().st_mtime,
            }
        except (OSError, ValueError, TypeError, AttributeError):
            logger.debug("Skipping unreadable record", exc_info=True)
    try:
        steps = load_trace_steps(trace_file)
    except (OSError, ValueError, TypeError, AttributeError):
        logger.debug("Skipping unreadable record", exc_info=True)
        return None
    if not steps:
        return None
    s0 = sum(1 for s in steps if s.decision.source == "s0")
    s1 = sum(1 for s in steps if s.decision.source == "s1")
    s2 = sum(1 for s in steps if s.decision.source == "s2")
    succeeded = not s0 and steps[-1].decision.action.kind == "done" and not steps[-1].action_error
    return {
        "rel_path": rel,
        "run_id": steps[0].run_id,
        "goal": steps[0].goal,
        "mode": "replay" if s0 > 0 else "hybrid",
        "succeeded": succeeded,
        "status": "passed" if succeeded else "failed",
        "stop_reason": "done" if succeeded else "unknown",
        "steps": len(steps),
        "s0_steps": s0,
        "s1_steps": s1,
        "s2_steps": s2,
        "mtime": trace_file.stat().st_mtime,
    }


def index_recent_trace_steps(
    runs_dir: Path | None,
    *,
    limit: int = 30,
) -> list[tuple[Path, str, list[TraceStep]]]:
    """Load recent `trace.jsonl` files under `runs_dir` (newest first, capped by `limit`)."""
    if runs_dir is None or not runs_dir.is_dir():
        return []
    indexed: list[tuple[Path, str, list[TraceStep]]] = []
    trace_files = sorted(
        runs_dir.rglob("trace.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    for tf in trace_files:
        run_dir = tf.parent
        rel = run_dir.relative_to(runs_dir).as_posix()
        try:
            steps = load_trace_steps(tf)
        except (OSError, ValueError, TypeError, AttributeError):
            logger.debug("Skipping unreadable record", exc_info=True)
            continue
        if steps:
            indexed.append((run_dir, rel, steps))
    return indexed


def load_review_state(runs_dir: Path) -> dict[str, str]:
    """Load Studio heal-review decisions from `runs/.review_state.json`."""
    path = runs_dir / ".review_state.json"
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, AttributeError):
            return {}
    return {}


def save_review_state(runs_dir: Path, state: dict[str, str]) -> None:
    """Persist Studio heal-review decisions to `runs/.review_state.json`."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / ".review_state.json"
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def compute_flakiness_stats(
    runs_dir: Path,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Aggregate pass/healed/fail rates per scenario/goal from recent runs."""
    entries = discover_run_entries(runs_dir)[:limit]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        key = str(e.get("goal") or e.get("run_id") or "unknown")
        grouped.setdefault(key, []).append(e)

    stats: list[dict[str, Any]] = []
    for goal, items in grouped.items():
        total = len(items)
        passes = sum(1 for i in items if i["status"] == "passed")
        healed = sum(1 for i in items if i["status"] == "recovered")
        fails = sum(1 for i in items if i["status"] == "failed")
        # Flaky if it has both successes and failures across recent runs
        flaky = (passes + healed) > 0 and fails > 0
        stats.append(
            {
                "goal": goal,
                "total": total,
                "pass_count": passes,
                "healed_count": healed,
                "fail_count": fails,
                "success_rate": round((passes + healed) / total, 3),
                "heal_rate": round(healed / total, 3),
                "fail_rate": round(fails / total, 3),
                "flaky": flaky,
                "latest_status": items[0]["status"],
            }
        )
    stats.sort(key=lambda s: (0 if s["flaky"] else (1 if s["fail_count"] > 0 else 2), -s["total"]))
    return stats
