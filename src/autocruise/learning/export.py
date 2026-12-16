"""Export reviewed trace data for weigh training."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from autocruise.ai.context import build_context
from autocruise.ai.providers.weigh import (
    ACTION_INSTRUCTIONS,
    DONE_INSTRUCTIONS,
    build_action_choices,
)
from autocruise.core.models import RunResult, TraceStep
from autocruise.evidence.store import discover_run_dirs as _discover_run_dirs
from autocruise.evidence.store import load_trace_steps


def trace_step_to_weigh_record(
    step: TraceStep,
    *,
    run_dir: Path,
    out_dir: Path,
    source_name: str | None = None,
    history: list[str] | None = None,
) -> dict[str, Any]:
    """Convert one `TraceStep` into `weigh`'s inline-`gold` JSONL record format."""
    action = step.decision.action
    is_done = action.kind == "done"

    questions: list[dict[str, Any]] = [
        {
            "type": "predicate",
            "name": "done",
            "instructions": DONE_INSTRUCTIONS,
            "gold": is_done,
        }
    ]

    if not is_done:
        choices = build_action_choices(step.elements)
        valid_values = {c["value"] for c in choices}

        # Free-text typing, coordinate taps (WebView/game), and taps omitted from
        # the choice set are delegated to System 2; teach System 1 to `escalate`.
        if action.kind == "tap" and action.target is not None:
            candidate = f"tap:{action.target}"
            action_gold = candidate if candidate in valid_values else "escalate"
        elif action.kind in ("scroll_down", "scroll_up", "back"):
            action_gold = action.kind
        else:
            action_gold = "escalate"

        questions.append(
            {
                "type": "choice",
                "name": "action",
                "instructions": ACTION_INSTRUCTIONS,
                "choices": choices,
                "gold": action_gold,
            }
        )

    frame_abs = (run_dir / step.image).resolve()
    rel_image = os.path.relpath(frame_abs, out_dir.resolve()).replace("\\", "/")

    context = step.context or build_context(
        step.goal,
        step.elements,
        history,
        current_app=step.current_app,
    )

    return {
        "id": f"{step.run_id}-step{step.step:02d}",
        "source": source_name or step.current_app or step.platform or "autocruise",
        "context": context,
        "image": rel_image,
        "questions": questions,
    }


def export_weigh_jsonl(
    run_paths: list[Path],
    out_path: Path,
    *,
    source_filter: Literal["all", "s1", "s2"] = "all",
    only_succeeded: bool = False,
    skip_errors: bool = True,
    source_name: str | None = None,
) -> int:
    """Export recorded traces into a `weigh` inline-gold training/calibration JSONL file."""
    run_dirs = _discover_run_dirs(run_paths)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    count = 0
    with out_path.open("w", encoding="utf-8") as f:
        for run_dir in run_dirs:
            if only_succeeded:
                meta_path = run_dir / "meta.json"
                if not meta_path.is_file():
                    continue
                meta = RunResult.model_validate_json(meta_path.read_text(encoding="utf-8"))
                if not meta.succeeded:
                    continue

            steps = load_trace_steps(run_dir / "trace.jsonl")
            history: list[str] = []
            for step in steps:
                action_short = step.decision.action.format_short()
                if skip_errors and step.action_error is not None:
                    history.append(action_short)
                    continue
                if source_filter != "all" and step.decision.source != source_filter:
                    history.append(action_short)
                    continue
                record = trace_step_to_weigh_record(
                    step,
                    run_dir=run_dir,
                    out_dir=out_path.parent,
                    source_name=source_name,
                    history=list(history),
                )
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
                history.append(action_short)
    return count
