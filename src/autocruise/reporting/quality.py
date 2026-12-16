"""Evaluate CI requirements independently from the test verdict."""

from pydantic import BaseModel, ConfigDict

from autocruise.core.models import Quality, RunResult


class QualityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fail_on_recovery: bool = False
    fail_on_retry: bool = False
    fail_on_skipped_checks: bool = False
    fail_on_unreviewed_checks: bool = False

    def evaluate(self, result: RunResult) -> Quality:
        checks = {
            "recovery": self.fail_on_recovery and result.recovery.actions,
            "retry": self.fail_on_retry and result.attempts > 1,
            "skipped_checks": self.fail_on_skipped_checks and result.verification.skipped,
            "unreviewed_checks": self.fail_on_unreviewed_checks and result.review_steps,
        }
        violations = [name for name, hit in checks.items() if hit]
        return Quality(passed=not violations, violations=violations)
