"""JUnit XML serializer for CI/CD integration (`autocruise replay --junit`)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from autocruise.core.models import RunResult


def render_junit_xml(
    results: list[RunResult],
    *,
    suite_name: str = "autocruise",
) -> str:
    """Render `RunResult` items as a standard JUnit XML document."""
    failures = sum(1 for r in results if not r.accepted)
    testsuites = ET.Element("testsuites")
    suite = ET.SubElement(
        testsuites,
        "testsuite",
        attrib={
            "name": suite_name,
            "tests": str(len(results)),
            "failures": str(failures),
            "errors": "0",
        },
    )

    for r in results:
        elapsed = r.duration_sec
        tc = ET.SubElement(
            suite,
            "testcase",
            attrib={
                "classname": suite_name,
                "name": r.goal or r.run_id,
                "time": f"{elapsed:.2f}",
            },
        )
        props = ET.SubElement(tc, "properties")
        for name, value in {
            "status": r.status,
            "attempts": r.attempts,
            "quality_passed": r.quality.passed,
            "quality_violations": ",".join(r.quality.violations),
            "skipped_checks": r.verification.skipped,
            "recovery_actions": r.recovery.actions,
            "interruptions": len(r.interruptions),
            "failure_code": r.failure.code if r.failure else "",
        }.items():
            ET.SubElement(props, "property", name=name, value=str(value))
        if not r.accepted:
            fail = ET.SubElement(
                tc,
                "failure",
                attrib={
                    "message": r.stop_reason
                    if not r.succeeded
                    else "Quality gate rejected: " + ", ".join(r.quality.violations),
                    "type": r.status.upper() if not r.succeeded else "QualityGate",
                },
            )
            lines = [
                f"run_id={r.run_id}",
                f"status={r.status}",
                f"stop_reason={r.stop_reason}",
                f"steps={r.steps} (s0={r.s0_steps}, s1={r.s1_steps}, s2={r.s2_steps}, recovery_actions={r.recovery.actions})",
            ]
            if r.failed_step is not None:
                lines.append(f"failed_step=#{r.failed_step} ({r.failed_intent})")
            if r.actual_texts:
                lines.append(f"actual_texts={r.actual_texts!r}")
            fail.text = "\n".join(lines)
    ET.indent(testsuites, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(testsuites, encoding="unicode") + "\n"


def write_junit_xml(
    results: list[RunResult],
    out_path: Path,
    *,
    suite_name: str = "autocruise",
) -> Path:
    """Write JUnit XML report to `out_path`."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        render_junit_xml(results, suite_name=suite_name),
        encoding="utf-8",
    )
    return out_path
