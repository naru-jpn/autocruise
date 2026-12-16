"""Restart only when no interaction has changed the initial state."""

from autocruise.core.models import RunResult


def can_retry(result: RunResult) -> bool:
    return bool(
        not result.succeeded
        and result.failure
        and result.failure.code in {"transport_error", "target_missing", "provider_transient"}
        and not result.evidence_suppressed
        and not result.interruptions
        and not result.metrics.actions
        and result.failed_step == 1
    )
