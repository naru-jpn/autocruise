"""Unit tests for the missing-ID (`accessibilityIdentifier`) report generator."""

from __future__ import annotations

from pathlib import Path

from autocruise.cli.main import main as cli_main
from autocruise.core.models import Action, Element, Frame, StepDecision, TraceStep
from autocruise.evidence.trace import TraceWriter
from autocruise.reporting.analysis import (
    build_missing_id_report_from_scenario,
    build_missing_id_report_from_traces,
    render_missing_id_html,
    render_missing_id_markdown,
)
from autocruise.scenarios.loader import save_scenario
from autocruise.scenarios.models import Locator, Scenario, ScenarioStep


def _seed_trace(runs_dir: Path) -> Path:
    run_dir = runs_dir / "run_01"
    w = TraceWriter(run_dir)
    w.write_step(
        TraceStep(
            run_id="run_01",
            step=1,
            goal="デイリーミッションを開く",
            platform="ios",
            current_app="com.example.tasks",
            image="frames/0001.jpg",
            elements=[
                Element(
                    index=0,
                    role="tap",
                    id="noticeIcon",
                    text="",
                    frame=Frame(x=16, y=77, width=25, height=25),
                ),
                Element(
                    index=1,
                    role="tap",
                    text="ホーム",
                    frame=Frame(x=25, y=773, width=74, height=54),
                ),
            ],
            context="Goal: デイリーミッションを開く",
            decision=StepDecision(source="s0", action=Action(kind="tap_xy", x=248.0, y=75.0)),
        ),
        b"\xff\xd8\xff\xe0FAKEJPEG",
    )
    w.write_step(
        TraceStep(
            run_id="run_01",
            step=2,
            goal="ホームに戻る",
            platform="ios",
            current_app="com.example.tasks",
            image="frames/0002.jpg",
            elements=[
                Element(
                    index=0,
                    role="tap",
                    text="ホーム",
                    frame=Frame(x=25, y=773, width=74, height=54),
                )
            ],
            context="Goal: ホームに戻る",
            decision=StepDecision(source="s0", action=Action(kind="tap", target=0)),
        ),
        b"\xff\xd8\xff\xe0FAKEJPEG2",
    )
    return run_dir / "trace.jsonl"


def test_missing_id_report_from_scenario_and_exports(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    _seed_trace(runs_dir)

    sc = Scenario(
        name="tasks_demo",
        app="com.example.tasks",
        platform="ios",
        steps=[
            ScenarioStep(action="tap", intent="お知らせ", locator=Locator(id="noticeIcon")),
            ScenarioStep(action="tap", intent="ホームに戻る", locator=Locator(text="ホーム")),
            ScenarioStep(action="tap_xy", intent="ゲーム操作", x=180, y=420, tap_xy_reason="canvas"),
            ScenarioStep(action="tap_xy", intent="デイリーミッションを開く", x=248, y=75),
        ],
    )

    rep = build_missing_id_report_from_scenario(sc, runs_dir=runs_dir)
    assert rep.critical_count == 1
    assert rep.recommended_count == 1
    assert len(rep.items) == 2
    assert rep.items[0].severity == "critical"
    assert rep.items[0].frame_path is not None
    assert rep.items[0].frame_rel_url == "/api/runs/run_01/frames/0001.jpg"

    # weak_only filters out text-only recommended items
    rep_weak = build_missing_id_report_from_scenario(sc, runs_dir=runs_dir, weak_only=True)
    assert rep_weak.critical_count == 1
    assert rep_weak.recommended_count == 0

    md = render_missing_id_markdown(rep)
    assert "ID 未設定レポート" in md
    assert "accessibilityIdentifier" in md
    assert "デイリーミッションを開く" in md

    html_out = render_missing_id_html(rep)
    assert "data:image/jpeg;base64," in html_out
    assert "<svg" in html_out

    # CLI test
    sc_path = tmp_path / "demo.yaml"
    save_scenario(sc, sc_path)
    out_html = tmp_path / "out" / "report.html"
    rc = cli_main(["report", "missing-ids", str(sc_path), "--runs-dir", str(runs_dir), "-o", str(out_html)])
    assert rc == 0
    assert out_html.is_file()
    assert "デイリーミッションを開く" in out_html.read_text(encoding="utf-8")


def test_missing_id_report_from_traces(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    tf = _seed_trace(runs_dir)
    rep = build_missing_id_report_from_traces([tf], name="run_01", runs_dir=runs_dir)
    assert rep.critical_count == 1
    assert rep.recommended_count == 1
    assert rep.items[0].action == "tap_xy"
    assert rep.items[1].action == "tap"
