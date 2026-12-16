"""Shared Studio configuration, background job manager, and path helpers."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException

from autocruise.evidence.store import safe_resolve
from autocruise.project.config import DEFAULT_DENY_WORDS, load_config
from autocruise.project.workspace import resolve_project_paths

from .services.capture import CaptureCoordinator
from .services.leases import DeviceLeases


@dataclass
class StudioSettings:
    workspace_dir: Path
    scenarios_dir: Path
    runs_dir: Path
    models_dir: Path | None = None
    baselines_dir: Path | None = None
    project_name: str = ""
    registry_path: Path | None = None
    rein_url: str = "http://127.0.0.1:7200"
    rein_token: str | None = None
    weigh_url: str = "http://127.0.0.1:8000"
    weigh_dir: Path | None = None
    weigh_model: str = "weigh-2b-base"
    user_models_dir: Path = field(default_factory=lambda: Path.home() / ".weigh" / "models")
    scrcpy_server: Path | None = None
    device_playback: bool = False
    demo: bool = False
    deny_words: list[str] = field(default_factory=lambda: list(DEFAULT_DENY_WORDS))


@dataclass
class ActiveJob:
    job_id: str
    kind: str
    label: str
    status: Literal["running", "done", "failed", "aborted"] = "running"
    scenario_file: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    logs: list[str] = field(default_factory=list)
    step_states: dict[int, dict[str, Any]] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    abort_event: threading.Event = field(default_factory=threading.Event)
    worker: threading.Thread | None = field(default=None, repr=False)


class JobManager:
    """Thread-safe registry for single-concurrency background jobs (replay / train)."""

    def __init__(self) -> None:
        self._jobs: dict[str, ActiveJob] = {}
        self._lock = threading.Lock()

    def register(self, job: ActiveJob) -> None:
        with self._lock:
            self._jobs[job.job_id] = job

    def get(self, job_id: str) -> ActiveJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def active(self) -> ActiveJob | None:
        with self._lock:
            for j in reversed(list(self._jobs.values())):
                if j.status == "running":
                    return j
        return None


@dataclass
class StudioContext:
    settings: StudioSettings
    leases: DeviceLeases = field(default_factory=DeviceLeases)
    jobs: JobManager = field(default_factory=JobManager)

    capture: CaptureCoordinator = field(init=False)

    def __post_init__(self):
        self.capture = CaptureCoordinator(
            self.leases, server=self.settings.scrcpy_server, playback=self.settings.device_playback
        )

    def switch_project(self, workspace_dir: Path) -> None:
        """Hot-switch Studio to another Pattern A project workspace."""
        root = Path(workspace_dir).resolve()
        cfg = load_config(root / "autocruise.toml")
        paths = resolve_project_paths(root, cfg)
        paths.scenarios_dir.mkdir(parents=True, exist_ok=True)
        paths.runs_dir.mkdir(parents=True, exist_ok=True)
        self.capture.reset_previews()
        self.settings.workspace_dir = paths.root
        self.settings.scenarios_dir = paths.scenarios_dir
        self.settings.runs_dir = paths.runs_dir
        self.settings.models_dir = paths.models_dir
        self.settings.weigh_model = cfg.weigh_model
        self.settings.baselines_dir = paths.baselines_dir
        self.settings.project_name = cfg.project_name or paths.root.name
        self.settings.deny_words = list(cfg.deny_words)


def safe_resolve_http(root: Path, rel: str) -> Path:
    try:
        return safe_resolve(root, rel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
