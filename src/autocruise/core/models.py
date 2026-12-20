"""Core data models for autocruise."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from .hierarchy import Hierarchy

ActionKind = Literal[
    "tap",
    "tap_xy",
    "swipe",
    "scroll_down",
    "scroll_up",
    "back",
    "type",
    "done",
    "escalate",
]

RunMode = Literal["hybrid", "s1-only", "s2-only", "replay"]


class Frame(BaseModel):
    """Bounding box of a UI element in device coordinates."""

    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2.0, self.y + self.height / 2.0)


class Element(BaseModel):
    """Summarized UI element returned by `rein serve` (`GET /devices/{serial}/elements`).

    `index` is 0-based to match the numbered bounding boxes drawn by
    `rein`'s `screenshot?annotate=1`.
    """

    index: int
    role: str
    parent_index: int | None = None
    type: str = ""
    text: str = ""
    id: str = ""
    selector: str = ""
    frame: Frame | None = None
    disabled: bool = False
    selected: bool = False
    focused: bool = False
    checked: bool = False


class DeviceInfo(BaseModel):
    """Connected device metadata from `rein serve`."""

    serial: str
    platform: str
    kind: str = ""
    state: str = ""
    model: str = ""
    screen_width: float = 0.0
    screen_height: float = 0.0
    screen_scale: float = 1.0

    @property
    def connected(self) -> bool:
        return self.state.lower() in ("device", "booted", "connected", "ready", "")


class AudioMetrics(BaseModel):
    """Per-step lightweight audio telemetry (Layer 1) with optional clip reference (Layer 2)."""

    duration_ms: int = 0
    sample_rate: int = 0
    channels: int = 0
    rms_db: float = -120.0
    peak_db: float = -120.0
    silent_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    clipping_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    active: bool = False
    clip_path: str | None = None


class Observation(BaseModel):
    """Single-step observation collected from `rein serve`."""

    step: int
    elements: list[Element] = Field(default_factory=list)
    hierarchy: Hierarchy | None = Field(default=None, exclude=True, repr=False)
    fresh: bool = Field(default=False, exclude=True)
    screenshot_bytes: bytes = Field(default=b"", exclude=True)
    image_media_type: str = "image/jpeg"
    platform: str = ""
    current_app: str = ""
    screen_width: float = 0.0
    screen_height: float = 0.0
    audio: AudioMetrics | None = None
    audio_pcm_bytes: bytes = Field(default=b"", exclude=True)

    def audio_wav_bytes(self) -> bytes:
        """Encode attached PCM16 audio into WAV bytes using `self.audio` format metadata."""
        if not self.audio_pcm_bytes or self.audio is None:
            return b""
        from autocruise.core.audio import (
            DEFAULT_AUDIO_CHANNELS,
            DEFAULT_AUDIO_SAMPLE_RATE,
            encode_wav_pcm16,
        )

        return encode_wav_pcm16(
            self.audio_pcm_bytes,
            sample_rate=self.audio.sample_rate or DEFAULT_AUDIO_SAMPLE_RATE,
            channels=self.audio.channels or DEFAULT_AUDIO_CHANNELS,
        )


class ActionOutcome(BaseModel):
    """Post-action state returned by `rein serve` (`?after=elements`)."""

    stable: bool | None = None
    changed: bool | None = None
    current_app: str = ""
    elements: list[Element] | None = None


class InteractionPoint(BaseModel, extra="forbid", strict=True, allow_inf_nan=False, frozen=True):
    """Fractional position in the full logical bounds of a tap target."""

    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)


class SwipeGesture(BaseModel, extra="forbid", strict=True, frozen=True):
    start: InteractionPoint
    end: InteractionPoint
    duration_ms: int = Field(ge=80, le=1200)

    @model_validator(mode="after")
    def movement(self):
        if self.start == self.end:
            raise ValueError("Swipe endpoints must differ.")
        return self


class Action(BaseModel):
    """Normalized mobile UI action chosen by System 1 or System 2."""

    kind: ActionKind
    swipe: SwipeGesture | None = None
    at: InteractionPoint | None = None
    target: int | None = None
    x: float | None = None
    y: float | None = None
    text: str | None = None
    reason: str = ""

    @model_validator(mode="after")
    def validate_position(self):
        if (self.kind == "swipe") != (self.swipe is not None):
            raise ValueError("Swipe requires a gesture.")
        if self.at is not None and (self.kind != "tap" or self.target is None):
            raise ValueError("A relative position requires a targeted tap.")
        return self

    def signature(
        self,
    ) -> tuple[str, int | None, int | None, int | None, str | None]:
        """Hashable signature used for stuck-loop detection."""
        rx = round(self.x) if self.x is not None else None
        ry = round(self.y) if self.y is not None else None
        return (self.kind, self.target, rx, ry, self.swipe.model_dump_json() if self.swipe else self.text)

    def format_short(self) -> str:
        if self.kind == "tap":
            suffix = f" at ({self.at.x:g}, {self.at.y:g})" if self.at else ""
            return f"tap[{self.target}]" + suffix
        if self.kind == "tap_xy":
            rx = round(self.x) if self.x is not None else "?"
            ry = round(self.y) if self.y is not None else "?"
            return f"tap_xy({rx},{ry})"
        if self.kind == "type":
            prefix = f"type[{self.target}]" if self.target is not None else "type"
            return f"{prefix}([redacted])"
        return self.kind


class S1Prediction(BaseModel):
    """Structured 2-question prediction returned by `weigh` (`POST /v1/decisions`).

    `action` holds either a base action (`scroll_down`, `scroll_up`, `back`,
    `escalate`) or an element tap (`tap:<index>`).
    """

    done_prob: float = Field(ge=0, le=1)
    action: str
    action_confidence: float = Field(ge=0, le=1)
    action_probabilities: dict[str, float] = Field(default_factory=dict)
    latency_ms: float = 0.0


class StepDecision(BaseModel):
    """Final decision for one control-loop step."""

    source: Literal["s0", "s1", "s2"]
    action: Action
    s1: S1Prediction | None = None
    escalation_reason: str | None = None
    latency_ms: float = 0.0


class TraceStep(BaseModel):
    """One recorded step in `runs/<run_id>/trace.jsonl`."""

    handler: str | None = None
    source_file: str | None = None
    source_step: int | None = None

    run_id: str
    step: int
    goal: str
    platform: str
    current_app: str = ""
    image: str
    elements: list[Element]
    context: str = ""
    decision: StepDecision
    audio: AudioMetrics | None = None
    ui_changed: bool | None = None
    action_error: str | None = None
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class Interruption(BaseModel):
    name: str
    step: int
    duration_sec: float = 0
    resolved: bool = False


class Category(StrEnum):
    CONFIGURATION = "configuration"
    DEVICE = "device"
    APPLICATION = "application"
    INTERACTION = "interaction"
    VERIFICATION = "verification"
    INTERRUPTION = "interruption"
    RECOVERY = "recovery"
    POLICY = "policy"
    PROVIDER = "provider"


class Failure(BaseModel):
    category: Category
    code: str
    message: str
    step: int | None = None
    source_file: str | None = None
    source_step: int | None = None
    locator: dict[str, Any] | None = None
    recoverable: bool = False


class Verification(BaseModel):
    passed: int = 0
    failed: int = 0
    skipped: int = 0


class Recovery(BaseModel):
    actions: int = 0
    suggested_locator: dict[str, str] | None = None
    attempts: int = 0
    model_calls: int = 0
    duration_ms: float = 0


class Metrics(BaseModel):
    total_ms: float = 0
    observation_ms: float = 0
    action_ms: float = 0
    waiting_ms: float = 0
    handler_ms: float = 0
    inference_ms: float = 0
    observations: int = 0
    actions: int = 0
    handlers: int = 0
    weigh_calls: int = 0
    remote_calls: int = 0
    retries: int = 0


class Attempt(BaseModel):
    run_id: str
    trace_path: str | None
    failure: Failure | None
    metrics: Metrics
    verification: Verification
    recovery: Recovery


class Quality(BaseModel):
    passed: bool = True
    violations: list[str] = Field(default_factory=list)


class ProviderUsage(BaseModel):
    model: str
    calls: int = 0
    duration_ms: float = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    roles: dict[str, int] = Field(default_factory=dict)


class AIUsage(BaseModel):
    calls: int = 0
    remote_calls: int = 0
    providers: dict[str, ProviderUsage] = Field(default_factory=dict)


class RunResult(BaseModel):
    """Summary of a completed `autocruise run` or `autocruise replay` execution."""

    schema_version: int = 3
    ai: AIUsage = Field(default_factory=AIUsage)
    triage: dict[str, str] | None = None
    failure: Failure | None = None
    metrics: Metrics = Field(default_factory=Metrics)
    verification: Verification = Field(default_factory=Verification)
    recovery: Recovery = Field(default_factory=Recovery)
    quality: Quality = Field(default_factory=Quality)
    attempts: int = 1
    previous_attempts: list[Attempt] = Field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.succeeded and self.quality.passed

    @model_validator(mode="before")
    @classmethod
    def normalize_status(cls, data):
        if isinstance(data, dict):
            data = dict(data)
            if "healed_steps" in data:
                data.setdefault("recovery", {"actions": data.pop("healed_steps")})
            if "status" not in data or data["status"] in ("pass", "fail", "healed"):
                data["status"] = (
                    "failed"
                    if not data.get("succeeded")
                    else "recovered"
                    if data.get("status") == "healed"
                    else "passed"
                )
        return data

    run_id: str
    goal: str
    mode: RunMode
    succeeded: bool
    status: Literal["passed", "recovered", "failed"]
    stop_reason: str
    steps: int
    s0_steps: int = 0
    s1_steps: int = 0
    s2_steps: int = 0
    duration_sec: float = 0.0
    interruptions: list[Interruption] = Field(default_factory=list)
    failed_source: str = ""
    review_steps: list[int] = Field(default_factory=list)
    evidence_suppressed: bool = False
    failed_step: int | None = None
    failed_intent: str = ""
    actual_texts: list[str] = Field(default_factory=list)
    device_info: dict[str, Any] = Field(default_factory=dict)
    trace_path: str | None = None
