"""Describe the decision and visual verification capabilities."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from autocruise.core.models import Action, Observation, S1Prediction


@runtime_checkable
class DecisionProvider(Protocol):
    """Protocol for fast System 1 decision engines."""

    def predict(
        self,
        goal: str,
        obs: Observation,
        history: list[str] | None = None,
        *,
        timeout: float | None = None,
        choices: list[dict[str, str]] | None = None,
    ) -> S1Prediction: ...


@runtime_checkable
class ActionProvider(Protocol):
    """Protocol for pluggable System 2 VLM backends (OpenAI, Gemini, Anthropic, etc.)."""

    def decide(
        self,
        goal: str,
        obs: Observation,
        history: list[str],
        s1_hint: S1Prediction | None = None,
        *,
        timeout: float | None = None,
        allowed: list[str] | None = None,
    ) -> Action: ...


@runtime_checkable
class VisionProvider(Protocol):
    """Protocol for Visual assertion."""

    def verify_visual(self, prompt: str, obs: Observation) -> tuple[bool, str]: ...


@runtime_checkable
class TriageProvider(Protocol):
    def triage_failure(
        self,
        goal: str,
        stop_reason: str,
        obs: Observation | None = None,
        history: list[str] | None = None,
    ) -> dict[str, str]: ...
