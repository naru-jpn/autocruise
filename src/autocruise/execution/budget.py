"""Recovery limits shared across steps and retries of one scenario."""

import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field, field_validator

from autocruise.core.models import Category, Recovery
from autocruise.execution.failures import StopExecution
from autocruise.scenarios.spec import Duration, Strict, seconds


class RecoveryLimits(Strict):
    allow: list[Literal["dismiss", "scroll"]] = Field(default_factory=lambda: ["dismiss", "scroll"])
    max_steps: int = Field(3, ge=1)
    max_attempts: int = Field(2, ge=1)
    timeout: Duration = "10s"
    scenario_max_steps: int = Field(10, ge=1)
    scenario_timeout: Duration = "30s"

    @field_validator("timeout", "scenario_timeout")
    @classmethod
    def positive(cls, value):
        if seconds(value) <= 0:
            raise ValueError("Recovery timeouts must be positive.")
        return value


@dataclass
class StepBudget:
    attempts: int = 0
    actions: int = 0
    elapsed: float = 0
    seen: set[tuple] = field(default_factory=set)


@dataclass
class Budget:
    limits: RecoveryLimits
    steps: dict[int, StepBudget] = field(default_factory=dict)
    actions: int = 0
    elapsed: float = 0

    @contextmanager
    def attempt(self, index: int, stats: Recovery):
        step = self.steps.setdefault(index, StepBudget())
        if step.attempts >= self.limits.max_attempts:
            raise StopExecution(Category.RECOVERY, "recovery_attempt_limit")
        self.check_actions(step)
        remaining = min(
            seconds(self.limits.timeout) - step.elapsed, seconds(self.limits.scenario_timeout) - self.elapsed
        )
        start = time.monotonic()
        deadline = start + remaining
        self.remaining(deadline)
        step.attempts += 1
        stats.attempts += 1
        try:
            yield step, deadline
        finally:
            duration = time.monotonic() - start
            step.elapsed += duration
            self.elapsed += duration
            stats.duration_ms += duration * 1000

    def check_actions(self, step):
        if self.actions >= self.limits.scenario_max_steps or step.actions >= self.limits.max_steps:
            raise StopExecution(Category.RECOVERY, "recovery_step_limit")

    @staticmethod
    def remaining(deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise StopExecution(Category.RECOVERY, "recovery_timeout")
        return left
