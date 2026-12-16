"""Unit tests for `autocruise.evidence.trace` and `autocruise export`."""

from __future__ import annotations

import json
from pathlib import Path

from autocruise.cli.main import main as cli_main
from autocruise.core.models import Action, Element, RunResult, StepDecision, TraceStep
from autocruise.evidence.trace import TraceWriter
from autocruise.learning.export import export_weigh_jsonl


def _make_step(
    run_id: str,
    step_no: int,
    source: str,
    action: Action,
    *,
    action_error: str | None = None,
) -> TraceStep:
    return TraceStep(
        run_id=run_id,
        step=step_no,
        goal="Wi-Fiをオンにする",
        platform="android",
        image=f"frames/{step_no:04d}.jpg",
        elements=[
            Element(index=0, role="tap", text="ネットワークとインターネット"),
            Element(index=1, role="input", text="検索"),
        ],
        context="Goal: Wi-Fiをオンにする\nElements:\n[0] tap ネットワークとインターネット\n[1] input 検索",
        decision=StepDecision(source=source, action=action),  # type: ignore[arg-type]
        action_error=action_error,
    )


def test_export_weigh_jsonl_inline_gold_format(tmp_path: Path) -> None:
    run_ok = tmp_path / "runs" / "run01"
    w1 = TraceWriter(run_ok)
    w1.write_step(_make_step("run01", 1, "s2", Action(kind="tap", target=0)), b"IMG1")
    w1.write_step(
        _make_step("run01", 2, "s2", Action(kind="type", target=1, text="wifi")),
        b"IMG2",
    )
    w1.write_step(
        _make_step("run01", 3, "s2", Action(kind="tap_xy", x=200, y=500)),
        b"IMG3",
    )
    w1.write_step(_make_step("run01", 4, "s1", Action(kind="scroll_down")), b"IMG4")
    w1.write_step(
        _make_step("run01", 5, "s2", Action(kind="tap", target=0), action_error="not_found: gone"),
        b"IMG5",
    )
    w1.write_step(_make_step("run01", 6, "s2", Action(kind="done")), b"IMG6")
    w1.write_meta(
        RunResult(
            run_id="run01",
            goal="Wi-Fiをオンにする",
            mode="hybrid",
            succeeded=True,
            stop_reason="done",
            steps=6,
            s1_steps=1,
            s2_steps=5,
            trace_path=str(w1.trace_path),
        )
    )

    run_fail = tmp_path / "runs" / "run02"
    w2 = TraceWriter(run_fail)
    w2.write_step(_make_step("run02", 1, "s2", Action(kind="back")), b"IMG6")
    w2.write_meta(
        RunResult(
            run_id="run02",
            goal="Wi-Fiをオンにする",
            mode="s2-only",
            succeeded=False,
            stop_reason="max_steps",
            steps=1,
            s1_steps=0,
            s2_steps=1,
            trace_path=str(w2.trace_path),
        )
    )

    out_jsonl = tmp_path / "data" / "train.jsonl"
    count = export_weigh_jsonl(
        [tmp_path / "runs"],
        out_jsonl,
        source_filter="s2",
        only_succeeded=True,
        source_name="android-settings",
    )
    # Step 1 (tap -> tap:0), Step 2 (type -> escalate), Step 3 (tap_xy -> escalate), Step 6 (done)
    assert count == 4

    records = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines()]
    assert [r["id"] for r in records] == [
        "run01-step01",
        "run01-step02",
        "run01-step03",
        "run01-step06",
    ]
    assert all(r["source"] == "android-settings" for r in records)

    # Relative image path resolves back to the actual saved JPEG
    assert (out_jsonl.parent / records[0]["image"]).resolve() == (run_ok / "frames" / "0001.jpg").resolve()

    # Step 1: tap -> done=False, unified action="tap:0"
    q1 = records[0]["questions"]
    assert [q["name"] for q in q1] == ["done", "action"]
    assert q1[0]["gold"] is False
    assert q1[1]["gold"] == "tap:0"
    assert "tap:0" in [c["value"] for c in q1[1]["choices"]]

    # Step 2: type -> done=False, action="escalate"
    q2 = records[1]["questions"]
    assert [q["name"] for q in q2] == ["done", "action"]
    assert q2[0]["gold"] is False
    assert q2[1]["gold"] == "escalate"

    # Step 3: tap_xy -> done=False, action="escalate"
    q3 = records[2]["questions"]
    assert [q["name"] for q in q3] == ["done", "action"]
    assert q3[1]["gold"] == "escalate"

    # Step 6: done -> done=True only
    q6 = records[3]["questions"]
    assert [q["name"] for q in q6] == ["done"]
    assert q6[0]["gold"] is True


def test_cli_export_command(tmp_path: Path) -> None:
    run_dir = tmp_path / "run_cli"
    w = TraceWriter(run_dir)
    step = _make_step("run_cli", 1, "s2", Action(kind="back")).model_copy(
        update={"current_app": "com.android.settings"}
    )
    w.write_step(step, b"IMG")
    out_path = tmp_path / "exported.jsonl"

    rc = cli_main(["export", "weigh", str(run_dir), "-o", str(out_path)])
    assert rc == 0
    lines = out_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["source"] == "com.android.settings"
    assert rec["questions"][1]["gold"] == "back"


def test_export_falls_back_to_escalate_when_tap_not_in_choices(tmp_path: Path) -> None:
    run_dir = tmp_path / "run_scroll_tap"
    w = TraceWriter(run_dir)
    step = TraceStep(
        run_id="run_scroll_tap",
        step=1,
        goal="test",
        platform="ios",
        image="frames/0001.jpg",
        elements=[
            Element(index=0, role="scroll", text=""),
            Element(index=1, role="tap", text="OK"),
        ],
        context="Goal: test",
        decision=StepDecision(source="s2", action=Action(kind="tap", target=0)),
    )
    w.write_step(step, b"IMG")
    out_path = tmp_path / "out.jsonl"
    export_weigh_jsonl([run_dir], out_path)
    rec = json.loads(out_path.read_text(encoding="utf-8").splitlines()[0])
    # index 0 is a `scroll` container (not in choices), so gold must safely become "escalate"
    assert rec["questions"][1]["gold"] == "escalate"


def test_trace_omits_context_rounds_frames_and_regenerates_on_export(tmp_path: Path) -> None:
    from autocruise.core.models import Frame

    run_dir = tmp_path / "run_compact"
    w = TraceWriter(run_dir)
    s1 = TraceStep(
        run_id="run_compact",
        step=1,
        goal="Open settings",
        platform="ios",
        current_app="com.example.app",
        image="frames/0001.jpg",
        elements=[
            Element(
                index=0,
                role="tap",
                id="btn_settings",
                text="Settings",
                frame=Frame(x=175.24666667, y=113.81111, width=82.8399999, height=19.3799999),
            )
        ],
        decision=StepDecision(source="s2", action=Action(kind="tap", target=0)),
    )
    s2 = TraceStep(
        run_id="run_compact",
        step=2,
        goal="Open settings",
        platform="ios",
        current_app="com.example.app",
        image="frames/0002.jpg",
        elements=[Element(index=0, role="text", text="Settings Title")],
        decision=StepDecision(source="s2", action=Action(kind="done")),
    )
    w.write_step(s1, b"IMG1")
    w.write_step(s2, b"IMG2")

    raw_line1 = json.loads(w.trace_path.read_text(encoding="utf-8").splitlines()[0])
    assert "context" not in raw_line1
    assert raw_line1["elements"][0]["frame"] == {
        "x": 175.2,
        "y": 113.8,
        "width": 82.8,
        "height": 19.4,
    }

    out_path = tmp_path / "weigh_export.jsonl"
    export_weigh_jsonl([run_dir], out_path)
    recs = [json.loads(l) for l in out_path.read_text(encoding="utf-8").splitlines()]
    assert len(recs) == 2
    assert "Goal: Open settings" in recs[0]["context"]
    assert "App: com.example.app" in recs[0]["context"]
    assert "[0] tap Settings" in recs[0]["context"]
    assert "tap[0]" in recs[1]["context"]  # regenerated history from step 1
