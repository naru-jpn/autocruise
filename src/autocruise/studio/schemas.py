"""Wire models for Studio v1. Core models stay independent of the UI."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from autocruise.scenarios.diagnostics import Diagnostic

Kind = Literal["scenario", "handler", "flow", "suite", "config"]


class Bootstrap(BaseModel):
    token: str


class ProjectInfo(BaseModel):
    demo: bool = False
    scenarios_dir: str
    name: str
    app: str | None
    profile: str
    flows_dir: str
    handlers_dir: str
    handlers: list[str]


class Entry(BaseModel):
    path: str
    kind: Kind


class Analysis(BaseModel):
    dependencies: list[str] = Field(default_factory=list)
    name: str | None
    step_count: int | None
    diagnostics: list[Diagnostic]


class Document(Entry, Analysis):
    format: Literal["yaml", "json", "toml"]
    source: str
    revision: str


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str


class Write(Source):
    allow_invalid: StrictBool = False


class Create(Write):
    path: str


class Draft(Source):
    path: str


class RunSummary(BaseModel):
    id: str
    goal: str
    status: Literal["passed", "failed", "recovered"]
    steps: int
    stop_reason: str
    mtime: float


class RunPage(BaseModel):
    items: list[RunSummary]
    next_offset: int | None


class ErrorDetail(BaseModel):
    code: Literal[
        "forbidden",
        "unauthorized",
        "invalid_request",
        "not_found",
        "method_not_allowed",
        "document_not_found",
        "document_invalid",
        "document_conflict",
        "revision_required",
        "storage_error",
        "internal_error",
        "session_conflict",
        "device_busy",
        "control_expired",
        "input_unknown",
        "stale_frame",
        "ios_setup_required",
        "duplicate_device_name",
        "device_unavailable",
    ]
    message: str
    path: str | None = None
    diagnostics: list[Diagnostic] | None = None


class ApiError(BaseModel):
    error: ErrorDetail


class StartSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    revision: str
    source: str | None = None
    mode: Literal["run", "debug", "step"] = "run"
    serial: str | None = None
    profile: str | None = None


Command = Literal["pause", "resume", "step", "stop"]
Phase = Literal[
    "created",
    "preparing",
    "running",
    "pausing",
    "paused",
    "stepping",
    "stopping",
    "stopped",
    "completed",
    "error",
]


class SessionEvent(BaseModel):
    session_id: str
    seq: int
    timestamp: float
    kind: Literal[
        "session.created",
        "session.preparing",
        "session.started",
        "session.pausing",
        "session.paused",
        "session.resumed",
        "session.stepping",
        "session.stopping",
        "session.stopped",
        "session.completed",
        "session.error",
        "manual.intervention",
        "run.started",
        "run.finished",
        "step.started",
        "step.passed",
        "step.recovered",
        "step.failed",
        "wait.started",
        "action.started",
        "action.finished",
        "observation.available",
        "handler.detected",
        "handler.finished",
        "recovery.started",
        "recovery.finished",
        "inference.started",
        "inference.finished",
        "retry.scheduled",
    ]
    state: Phase
    debug: bool
    intervened: bool
    run_id: str | None
    attempt: int
    serial: str | None
    index: int | None
    parent_index: int | None
    observation: int
    completed_steps: int = 0
    recovered_steps: tuple[int, ...] = ()
    failed_step: int | None = None
    failure_code: str | None = None
    result: Literal["passed", "recovered", "failed"] | None
    error: Literal["device_busy", "execution_error", "device_unavailable", "platform_mismatch"] | None


class SessionSnapshot(BaseModel):
    path: str
    revision: str
    source_hash: str
    profile: str
    step_count: int
    evidence_suppressed: bool
    latest: SessionEvent


class ReviewStep(BaseModel):
    before: bool = False
    after: bool = False
    last: bool = False
    marker: list[float] | None = None


class RecordedStep(BaseModel):
    number: int
    action: str
    goal: str
    error: str | None
    image: str | None
    source_step: int | None


class RecordedRun(BaseModel):
    path: str | None
    source_hash: str | None
    steps: list[RecordedStep]
