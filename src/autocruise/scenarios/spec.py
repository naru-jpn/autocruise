"""The on-disk language. Each step has exactly one verb."""

from __future__ import annotations

import json
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator

from autocruise.core.models import InteractionPoint

Name = Annotated[StrictStr, Field(min_length=1, pattern=r"\S")]
Ref = Annotated[StrictStr, Field(pattern=r"^[\w-]+(/[\w-]+)*$")]
Duration = Annotated[StrictStr, Field(pattern=r"^(0|[1-9]\d*)(\.\d+)?(ms|s|m)$")]


def seconds(value: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m)", value)
    if not match:
        raise ValueError(f"Invalid duration {value!r}. Use e.g. 500ms, 5s or 1m.")
    if not math.isfinite(float(match[1]) * 60):
        raise ValueError("Duration is too large.")
    return float(match[1]) * {"ms": 0.001, "s": 1, "m": 60}[match[2]]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def reject_nulls(cls, data):
        if isinstance(data, dict) and any(v is None for v in data.values()):
            raise ValueError("Omit unused fields instead of specifying null.")
        return data


class Target(Strict):
    id: Name | None = None
    text: Name | None = None
    contains: Name | None = None
    role: Name | None = None
    selector: Name | None = None
    index: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def valid(self):
        if not any((self.id, self.text, self.contains, self.role, self.selector)):
            raise ValueError("Specify an id, text, contains, role or selector.")
        if self.text and self.contains:
            raise ValueError("Choose text or contains.")
        return self

    def describe(self):
        def render(value):
            if (
                isinstance(value, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", value)
                and value.lower() not in {"true", "false", "null"}
            ):
                return value
            if isinstance(value, str) and value.isprintable():
                return "'" + value.replace("'", "''") + "'"
            return json.dumps(value, ensure_ascii=False)

        return ", ".join(
            f"{key}: {render(value)}" for key, value in self.model_dump(exclude_none=True).items()
        )

    def missing(self, elements):
        """Suggest only unique alternatives derived from the authored label.
        Never copy other screen content into diagnostics or change the actual target.
        """
        message = f"No matching element found ({self.describe()})."
        if self.text and not (self.id or self.selector or self.index is not None):
            filters = {"role": self.role} if self.role else {}
            candidates = [
                Target(selector="text=" + json.dumps(self.text, ensure_ascii=False), **filters),
                Target(contains=self.text, **filters),
            ]
            suggestions = []
            for candidate in candidates:
                hits = candidate.matches(elements)
                if len(hits) == 1 and not hits[0].disabled:
                    suggestions.append("{ " + candidate.describe() + " }")
            if suggestions:
                return message + " Review in Inspector before using " + " or ".join(suggestions) + "."
        return message + " Check the screen and locator in Studio Inspector."

    @staticmethod
    def position(e):
        return (
            e.frame.y if e.frame else float("inf"),
            e.frame.x if e.frame else float("inf"),
            e.index,
        )

    def matches(self, elements):
        hits = [
            e
            for e in elements
            if (not self.id or e.id == self.id)
            and (not self.role or e.role == self.role)
            and (not self.selector or e.selector == self.selector)
            and (not self.text or e.text == self.text)
            and (not self.contains or self.contains in e.text)
        ]
        if self.index is not None:
            hits.sort(key=self.position)
            return hits[self.index : self.index + 1]
        return hits


class Audio(Strict):
    active: bool | None = None
    min_rms_db: float | None = None
    max_rms_db: float | None = None
    max_silent_ratio: float | None = Field(None, ge=0, le=1)
    max_clipping_ratio: float | None = Field(None, ge=0, le=1)
    save_clip: bool = False

    @model_validator(mode="after")
    def valid(self):
        if not self.model_fields_set - {"save_clip"}:
            raise ValueError("Specify an audio check.")
        return self


class Layout(Strict):
    no_overlap: bool = False
    not_blank: bool = False
    no_offscreen: bool = False
    max_overlap_ratio: float = Field(0.45, ge=0.05, le=1)

    @model_validator(mode="after")
    def valid(self):
        if not (self.no_overlap or self.not_blank or self.no_offscreen):
            raise ValueError("Enable a layout check.")
        return self


class Condition(Strict):
    visible: Target | None = None
    hidden: Target | None = None
    app: Name | None = None
    min_elements: int | None = Field(None, gt=0)
    audio: Audio | None = None
    layout: Layout | None = None
    all: list[Condition] | None = Field(None, min_length=1)
    any: list[Condition] | None = Field(None, min_length=1)

    @model_validator(mode="after")
    def single(self):
        if len(self.model_fields_set & Condition.model_fields.keys()) != 1:
            raise ValueError("Specify one condition. Combine conditions using all or any.")
        return self

    @property
    def save_clip(self):
        return bool(self.audio and self.audio.save_clip) or any(
            c.save_clip for c in self.all or self.any or []
        )

    def check(self, obs):
        from autocruise.verification.audio import AudioCheckConfig, check_audio
        from autocruise.verification.layout import LayoutCheckConfig, check_layout

        if self.all or self.any:
            errors = []
            for child in self.all or self.any:
                ok, reason = child.check(obs)
                if ok and self.any:
                    return True, None
                if not ok:
                    errors.append(reason)
            ok = not errors
            return ok, None if ok else " / ".join(errors)
        if self.audio:
            config = self.audio.model_dump(exclude_none=True)
            config["expect_active"] = config.pop("active", None)
            ok, issues = check_audio(obs.audio, AudioCheckConfig(**config))
            return ok, None if ok else ", ".join(issues)
        if self.layout:
            x = self.layout
            ok, issues = check_layout(
                obs,
                LayoutCheckConfig(
                    detect_overlap=x.no_overlap,
                    detect_blank_screen=x.not_blank,
                    detect_offscreen=x.no_offscreen,
                    max_overlap_ratio=x.max_overlap_ratio,
                ),
            )
            return ok, None if ok else ", ".join(issues)
        if self.app:
            if self.app != obs.current_app:
                return (
                    False,
                    f"Expected app {self.app!r} in the foreground. Check the app and its launch state.",
                )
        elif self.min_elements:
            if len(obs.elements) < self.min_elements:
                return False, f"Expected at least {self.min_elements} elements, found {len(obs.elements)}."
        elif self.visible and not self.visible.matches(obs.elements):
            return False, self.visible.missing(obs.elements)
        elif self.hidden and self.hidden.matches(obs.elements):
            return False, f"An element expected to disappear is still present ({self.hidden.describe()})."
        return True, None


class Timed(Strict):
    timeout: Duration | None = None


class Expect(Condition, Timed):
    hold: Duration | None = Field(None, alias="for")
    review: bool = False

    @model_validator(mode="after")
    def timing(self):
        if self.hold and self.timeout and seconds(self.hold) > seconds(self.timeout):
            raise ValueError("'for' must fit within timeout.")
        return self


class Point(Strict):
    x: float = Field(ge=0)
    y: float = Field(ge=0)


class Coordinate(Timed):
    point: Point
    reason: Literal["canvas", "missing_id"]


class Tap(Target, Timed):
    at: InteractionPoint | None = None


class Type(Timed):
    into: Target | Literal["focused"]
    text: StrictStr | None = None
    secret: Annotated[StrictStr, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")] | None = None

    @model_validator(mode="after")
    def valid(self):
        if (self.text is None) == (self.secret is None):
            raise ValueError("Specify either text or secret.")
        return self


class Call(Strict):
    flow: Ref
    arguments: dict[str, StrictStr] = Field(alias="with")


class Vision(Strict):
    prompt: Name


class Step(Strict):
    intent: Name | None = None


class TapStep(Step):
    tap: Tap | Coordinate


class TypeStep(Step):
    type: Type


class BackStep(Step):
    back: Strict


class Swipe(Strict):
    start: InteractionPoint = Field(alias="from")
    to: InteractionPoint
    duration: Duration

    @model_validator(mode="after")
    def check(self):
        ms = seconds(self.duration) * 1000
        if not 80 <= ms <= 1200 or not math.isclose(ms, round(ms)):
            raise ValueError("Use a whole number of milliseconds between 80ms and 1200ms.")
        if self.start == self.to:
            raise ValueError("Swipe endpoints must differ.")
        return self


class SwipeStep(Step):
    swipe: Swipe


class ScrollStep(Step):
    scroll: Literal["up", "down"]


class ExpectStep(Step):
    expect: Expect


class IncludeStep(Step):
    include: Ref | Call


class VisionStep(Step):
    vision: Vision


Deterministic = TapStep | TypeStep | BackStep | SwipeStep | ScrollStep | ExpectStep
Verb = Deterministic | IncludeStep | VisionStep


class Setup(Strict):
    relaunch: bool = False
    open_url: Name | None = None


class ScenarioFile(Strict):
    name: Name
    app: Name | None = None
    platform: Literal["ios", "android"] | None = None
    setup: Setup | None = None
    vars: dict[str, StrictStr] = Field(default_factory=dict)
    handlers: list[Ref] | None = None
    steps: list[Verb] = Field(min_length=1)


class Input(Strict):
    required: bool = False
    default: StrictStr | None = None


class Flow(Strict):
    name: Name
    inputs: dict[str, Input] = Field(default_factory=dict)
    steps: list[Verb] = Field(min_length=1)


class Handler(Strict):
    name: Name
    when: Condition
    steps: list[Deterministic] | None = Field(None, min_length=1)
    fail: Name | None = None
    limit: int = Field(3, ge=1)
    timeout: Duration = "5s"

    @model_validator(mode="after")
    def valid(self):
        if bool(self.steps) == bool(self.fail):
            raise ValueError("Specify steps or fail.")
        if any(isinstance(s, TypeStep) and s.type.secret for s in self.steps or []):
            raise ValueError("Handlers cannot enter secrets.")
        if seconds(self.timeout) <= 0:
            raise ValueError("Handler timeout must be positive.")
        return self
