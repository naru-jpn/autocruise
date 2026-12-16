"""Define replay limits and check proposed actions against the active policy."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from autocruise.core.models import (
    Action,
    Element,
)
from autocruise.execution.budget import RecoveryLimits
from autocruise.reporting.quality import QualityPolicy

FallbackMode = Literal["none", "s1", "s2", "hybrid"]
AiAssertMode = Literal["off", "on", "diff"]


class ReplayConfig(BaseModel):
    """Configuration for `Replayer` (System 0 replay + constrained recovery)."""

    fallback: FallbackMode = "none"
    min_anchor_overlap: float = Field(default=0.5, ge=0.0, le=1.0)
    limits: RecoveryLimits = Field(default_factory=RecoveryLimits)
    quality: QualityPolicy = Field(default_factory=QualityPolicy)
    theta_done: float = Field(default=0.85, ge=0.0, le=1.0)
    theta_action: float = Field(default=0.80, ge=0.0, le=1.0)
    strict_locators: bool = False
    ai_assert: AiAssertMode = "off"
    baseline_dir: Path | None = None
    detect_app_crash: bool = True
    read_only: bool = False
    deny_words: list[str] = Field(default_factory=list)
    step_wait_sec: float = Field(default=0.0, ge=0.0)
    step_poll_interval_sec: float = Field(default=0.4, ge=0.0)

    def check_action(self, action: Action, elements: list[Element]) -> str | None:
        if not self.read_only:
            return None
        if action.kind == "type":
            return "read_only_blocked:type"
        if action.kind == "tap" and action.target is not None and 0 <= action.target < len(elements):
            txt = elements[action.target].text
            for word in self.deny_words:
                if word and word in txt:
                    return f"read_only_blocked:deny_word({word!r})"
        return None


def recovery_permission(cfg: ReplayConfig, action: Action, elements: list[Element]) -> str | None:
    """Only a uniquely identified direct child of a modal can be dismissed."""
    if cfg.read_only or cfg.fallback == "none":
        return "recovery_disabled"
    if any(v is not None for v in (action.x, action.y, action.text, action.at)):
        return "unsupported_parameters"
    if action.kind in ("scroll_up", "scroll_down") and action.target is None:
        return None if "scroll" in cfg.limits.allow else "scroll_disabled"
    if action.kind != "tap" or "dismiss" not in cfg.limits.allow:
        return "action_not_allowed"
    dialogs = [el for el in elements if el.role in {"dialog", "alert", "modal"}]
    if len(dialogs) != 1:
        return "unverified_dialog"
    modal = dialogs[0]
    candidates = [
        el
        for el in elements
        if el.role in {"tap", "button"}
        and el.parent_index == modal.index
        and el.text.strip().casefold() in {"close", "dismiss", "cancel", "閉じる", "キャンセル"}
    ]
    if len(candidates) != 1:
        return "ambiguous_dismiss"
    button = candidates[0]
    if (
        button.disabled
        or action.target != button.index
        or not 0 <= button.index < len(elements)
        or elements[button.index] is not button
        or not 0 <= modal.index < len(elements)
        or elements[modal.index] is not modal
        or not button.selector
        or sum(el.selector == button.selector for el in elements) != 1
    ):
        return "unverified_dismiss"
    if any(word and word.casefold() in button.text.casefold() for word in cfg.deny_words):
        return "denied_dismiss"
    return None
