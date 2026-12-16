"""Summarize final attempts in scenario order."""

from autocruise.core.models import RunResult


def summarize(results: list[RunResult]) -> dict:
    counts = {
        key: sum(getattr(r, key) for r in results) for key in ("steps", "s0_steps", "s1_steps", "s2_steps")
    }
    succeeded = all(r.succeeded for r in results)
    return {
        "status": "failed"
        if not succeeded
        else ("recovered" if any(r.status == "recovered" for r in results) else "passed"),
        "accepted": all(r.accepted for r in results),
        "quality": {
            "passed": all(r.quality.passed for r in results),
            "violations": sorted({v for r in results for v in r.quality.violations}),
        },
        "attempts": sum(r.attempts for r in results),
        "succeeded": succeeded,
        **counts,
        "results": [r.model_dump(mode="json") for r in results],
    }
