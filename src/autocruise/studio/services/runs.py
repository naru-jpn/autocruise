"""Read only the summaries needed to display one history page."""

import re
from pathlib import Path

from autocruise.evidence.store import load_trace_steps, summarize_trace

from ..errors import Problem
from ..schemas import RecordedRun, RecordedStep, RunPage, RunSummary, SessionSnapshot
from ..state import StudioSettings
from .documents import check_root


def list_runs(settings: StudioSettings, offset: int, limit: int) -> RunPage:
    folder = check_root(settings.workspace_dir.resolve(), settings.runs_dir)
    candidates = []
    for trace in folder.rglob("trace.jsonl"):
        if trace.is_symlink() or (trace.parent / "meta.json").is_symlink():
            continue
        try:
            if trace.is_file():
                candidates.append((trace.stat().st_mtime_ns, trace))
        except FileNotFoundError:
            continue
    candidates.sort(reverse=True)
    items = []
    page = candidates[offset : offset + limit]
    for _, trace in page:
        try:
            entry = summarize_trace(folder, trace)
        except FileNotFoundError:
            continue
        if entry:
            items.append(RunSummary(id=entry["rel_path"], **entry))
    end = offset + len(page)
    return RunPage(items=items, next_offset=end if end < len(candidates) else None)


def recorded_directory(settings, run):
    root = check_root(settings.workspace_dir.resolve(), settings.runs_dir)
    path = root / run
    if (
        not run
        or run == "."
        or "\x00" in run
        or Path(run).is_absolute()
        or path.resolve() != path
        or not path.is_relative_to(root)
        or ".." in path.parts
        or (path / "trace.jsonl").is_symlink()
        or not (path / "trace.jsonl").is_file()
    ):
        raise Problem(404, "not_found", "Run unavailable.")
    return path


def recorded_run(settings, run):
    directory = recorded_directory(settings, run)
    info = directory.parent / "session.json"
    snapshot = None
    if (
        directory != settings.runs_dir.resolve()
        and directory.parent != settings.runs_dir.resolve()
        and info.is_file()
        and not info.is_symlink()
    ):
        try:
            snapshot = SessionSnapshot.model_validate_json(info.read_bytes())
        except (ValueError, OSError):
            pass
    try:
        trace = load_trace_steps(directory / "trace.jsonl")
    except (ValueError, OSError) as exc:
        raise Problem(404, "not_found", "Trace unavailable.") from exc
    steps = [
        RecordedStep(
            number=t.step,
            action=t.decision.action.kind,
            goal=t.goal,
            error=t.action_error,
            image=t.image if re.fullmatch(r"frames/[0-9]+\.jpg", t.image) else None,
            source_step=t.source_step
            if snapshot and not t.handler and t.source_file == Path(snapshot.path).name
            else None,
        )
        for t in trace
    ]
    return RecordedRun(
        path=snapshot.path if snapshot else None,
        source_hash=snapshot.source_hash if snapshot else None,
        steps=steps,
    )


def recorded_image(settings, run, image):
    directory = recorded_directory(settings, run)
    path = directory / image
    if not re.fullmatch(r"frames/[0-9]+\.jpg", image) or path.resolve() != path or not path.is_file():
        raise Problem(404, "not_found", "Image unavailable.")
    return path.read_bytes()
