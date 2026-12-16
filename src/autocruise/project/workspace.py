"""Pattern A Project workspace scaffolding and local multi-project registry (`~/.autocruise/projects.toml`)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from autocruise.project.config import AutocruiseConfig, load_config

DEFAULT_REGISTRY_PATH = Path.home() / ".autocruise" / "projects.toml"


@dataclass(frozen=True)
class ProjectPaths:
    root: Path
    flows_dir: Path
    scenarios_dir: Path
    suites_dir: Path
    baselines_dir: Path
    runs_dir: Path
    models_dir: Path


class ProjectEntry(BaseModel):
    name: str
    path: str


def resolve_project_paths(
    workspace_dir: Path,
    cfg: AutocruiseConfig | None = None,
) -> ProjectPaths:
    """Resolve all asset directories relative to a Project workspace root."""
    root = Path(workspace_dir).resolve()
    cfg = cfg or load_config(root / "autocruise.toml")
    return ProjectPaths(
        root=root,
        flows_dir=(root / cfg.flows_dir).resolve(),
        scenarios_dir=(root / cfg.scenarios_dir).resolve(),
        suites_dir=(root / cfg.suites_dir).resolve(),
        baselines_dir=(root / cfg.baselines_dir).resolve(),
        runs_dir=(root / cfg.runs_dir).resolve(),
        models_dir=(root / cfg.models_dir).resolve(),
    )


def init_project(
    target_dir: Path,
    *,
    name: str | None = None,
    app: str | None = None,
) -> Path:
    """Create a minimal workspace without replacing existing files."""
    import json

    root = Path(target_dir).resolve()
    (root / "scenarios").mkdir(parents=True, exist_ok=True)
    manifest = root / "autocruise.toml"
    if not manifest.exists():

        def quote(text):
            return json.dumps(text, ensure_ascii=False)

        lines = ["[project]", "name = " + quote(name or root.name)]
        if app:
            lines.append("app = " + quote(app))
        lines.append('runs_dir = ".autocruise/runs"')
        manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ignore = root / ".gitignore"
    if not ignore.exists():
        ignore.write_text(".autocruise/\n.env.local\nreports/\n", encoding="utf-8")
    return root


def load_project_registry(registry_path: Path | None = None) -> list[ProjectEntry]:
    """Read registered local project paths from `~/.autocruise/projects.toml`."""
    p = registry_path or DEFAULT_REGISTRY_PATH
    if not p.is_file():
        return []
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
        raw_list = data.get("projects") or []
        return [ProjectEntry.model_validate(item) for item in raw_list if isinstance(item, dict)]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def save_project_registry(
    entries: list[ProjectEntry],
    registry_path: Path | None = None,
) -> Path:
    """Persist local project registry as clean TOML."""
    p = registry_path or DEFAULT_REGISTRY_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for e in entries:
        esc_name = e.name.replace('"', '\\"')
        esc_path = e.path.replace('"', '\\"')
        lines.append("[[projects]]")
        lines.append(f'name = "{esc_name}"')
        lines.append(f'path = "{esc_path}"')
        lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def register_project(
    workspace_dir: Path,
    *,
    name: str | None = None,
    registry_path: Path | None = None,
) -> ProjectEntry:
    """Register (or update) `workspace_dir` in the local multi-project registry."""
    resolved = str(Path(workspace_dir).resolve())
    cfg = load_config(Path(resolved) / "autocruise.toml")
    entry = ProjectEntry(name=name or cfg.project_name or Path(resolved).name, path=resolved)
    entries = load_project_registry(registry_path)
    updated = [e for e in entries if str(Path(e.path).resolve()) != resolved]
    updated.append(entry)
    save_project_registry(updated, registry_path)
    return entry
