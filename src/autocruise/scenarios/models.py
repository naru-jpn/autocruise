"""Internal execution records lowered from authored files or recorded traces."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from autocruise.core.models import Element, Frame, InteractionPoint, SwipeGesture
from autocruise.scenarios.spec import Expect, Handler, Target

ScenarioActionKind = Literal[
    "tap",
    "tap_xy",
    "swipe",
    "scroll_down",
    "scroll_up",
    "back",
    "type",
    "assert",
    "wait_for",
    "ai_assert",
    "include",
]
TapXYReason = Literal["", "canvas", "missing_id"]
LocatorHealth = Literal["strong", "medium", "weak"]

_PURE_CLOCK_RE = re.compile(r"^[\d:./\-\s#]+$")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_RESOURCE_LABEL_RE = re.compile(
    r"^(?:ic|icon|img|btn|tab|nav|bg)_[A-Za-z0-9_]+$|^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$"
)


def is_resource_label(text: str) -> bool:
    """Return True when `text` looks like an image asset or internal snake_case identifier."""
    return bool(_RESOURCE_LABEL_RE.match(text.strip()))


# Common OS status bar labels that should never be chosen as app-screen anchors.
_STATUS_BAR_NOISE = frozenset({"消音モード", "Wi-Fi", "5G", "4G", "LTE"})


def _substitute_vars(value: str, variables: dict[str, str]) -> str:
    """Substitute `${var}` from `variables` only."""
    if "${" not in value:
        return value

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables:
            return variables[key]
        raise ValueError(f"Undefined variable: {key}")

    return _VAR_RE.sub(_replace, value)


class Locator(BaseModel):
    """Multi-tier deterministic locator for a UI element."""

    id: str = ""
    role: str = ""
    text: str = ""
    selector: str = ""
    contains: str = ""
    nth: int | None = None

    def target(self):
        values = {k: v for k, v in self.model_dump(exclude={"frame", "nth"}).items() if v}
        if self.nth is not None:
            values["index"] = self.nth
        return Target(**values)

    frame: Frame | None = None

    def to_element(self, index: int = 0) -> Element:
        return Element(
            index=index,
            role=self.role,
            id=self.id,
            text=self.text,
            selector=self.selector,
            frame=self.frame,
        )


from autocruise.verification.assertions import ScreenExpect


class ScenarioSetup(BaseModel):
    """Optional precondition setup executed before step 1 of a scenario."""

    relaunch: bool = False
    open_url: str = ""


class ScenarioStep(BaseModel):
    """One declarative step in a replayable scenario."""

    condition: Expect | None = None
    timeout: str | None = None
    secret: str | None = None
    arguments: dict[str, str] = Field(default_factory=dict)
    origin: str = Field("", exclude=True)
    position: int = 0
    parent_position: int | None = Field(None, exclude=True)
    action: ScenarioActionKind
    intent: str = ""
    locator: Locator | None = None
    x: float | None = None
    y: float | None = None
    swipe: SwipeGesture | None = None
    at: InteractionPoint | None = None
    tap_xy_reason: TapXYReason = ""
    text: str | None = None
    prompt: str = ""
    include: str = ""
    timeout_sec: float = 5.0
    poll_interval_sec: float = 0.5
    guard: ScreenExpect | None = None
    expect: ScreenExpect | None = None

    @model_validator(mode="after")
    def _validate_step_fields(self) -> ScenarioStep:
        if (self.action == "swipe") != (self.swipe is not None):
            raise ValueError("Swipe requires a gesture.")
        if self.at is not None and (self.action != "tap" or self.locator is None):
            raise ValueError("A relative position requires a tap locator.")
        if self.action == "include" and not self.include.strip():
            raise ValueError("action='include' requires a non-empty `include` path")
        return self

    @property
    def wants_audio_clip(self) -> bool:
        """Whether this step explicitly requests saving a Layer 2 audio clip."""
        return bool(self.condition and self.condition.save_clip) or bool(
            self.expect and self.expect.audio_check and self.expect.audio_check.save_clip
        )


class Scenario(BaseModel):
    """Declarative scenario compiled from traces or authored/edited by hand."""

    handlers: list[str] | None = None
    active_handlers: list[Handler] = Field(default_factory=list, exclude=True)
    authored: bool = False
    schema_version: int = 1
    name: str
    app: str = ""
    platform: str = ""
    strict_locators: bool = False
    setup: ScenarioSetup | None = None
    vars: dict[str, str] = Field(default_factory=dict)
    steps: list[ScenarioStep] = Field(default_factory=list)

    def with_vars(self, overrides: dict[str, str] | None = None) -> Scenario:
        """Resolve declared variables for programmatically constructed steps."""
        if self.authored:
            return self
        merged = dict(self.vars)
        if overrides:
            merged.update(overrides)

        def _sub_expect(exp: ScreenExpect | None) -> ScreenExpect | None:
            if exp is None:
                return None
            return ScreenExpect(
                app=_substitute_vars(exp.app, merged),
                all_id=[_substitute_vars(t, merged) for t in exp.all_id],
                any_id=[_substitute_vars(t, merged) for t in exp.any_id],
                not_id=[_substitute_vars(t, merged) for t in exp.not_id],
                all_text=[_substitute_vars(t, merged) for t in exp.all_text],
                any_text=[_substitute_vars(t, merged) for t in exp.any_text],
                not_text=[_substitute_vars(t, merged) for t in exp.not_text],
                min_elements=exp.min_elements,
                layout_check=exp.layout_check,
                audio_check=exp.audio_check,
            )

        new_steps: list[ScenarioStep] = []
        for st in self.steps:
            loc = (
                st.locator.model_copy(
                    update={
                        "id": _substitute_vars(st.locator.id, merged),
                        "text": _substitute_vars(st.locator.text, merged),
                        "selector": _substitute_vars(st.locator.selector, merged),
                    }
                )
                if st.locator is not None
                else None
            )
            new_steps.append(
                st.model_copy(
                    update={
                        "intent": _substitute_vars(st.intent, merged),
                        "locator": loc,
                        "text": _substitute_vars(st.text, merged) if st.text is not None else None,
                        "prompt": _substitute_vars(st.prompt, merged),
                        "guard": _sub_expect(st.guard),
                        "expect": _sub_expect(st.expect),
                    }
                )
            )
        setup = (
            self.setup.model_copy(update={"open_url": _substitute_vars(self.setup.open_url, merged)})
            if self.setup is not None
            else None
        )
        return self.model_copy(update={"vars": merged, "setup": setup, "steps": new_steps})
