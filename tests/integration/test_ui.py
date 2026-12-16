"""Unit tests for the local autocruise Studio FastAPI backend."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from autocruise.core.models import (
    Action,
    Element,
    Frame,
    RunResult,
    StepDecision,
    TraceStep,
)
from autocruise.evidence.trace import TraceWriter
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.models import Locator, Scenario, ScenarioStep
from autocruise.studio import StudioSettings, create_app


def _seed_workspace(tmp_path: Path) -> tuple[StudioSettings, TestClient]:
    scenarios_dir = tmp_path / "scenarios"
    runs_dir = tmp_path / "runs"
    weigh_dir = tmp_path / "weigh"
    (weigh_dir / "models" / "weigh-2b-test").mkdir(parents=True, exist_ok=True)
    (weigh_dir / "models" / "weigh-2b-test" / "weigh.json").write_text(
        json.dumps(
            {
                "name": "weigh-2b-test",
                "base_model": "Qwen/Qwen3.5-2B",
                "adapter": "adapter",
                "calibration": {"predicate": 1.15, "choice": 1.2},
            }
        ),
        encoding="utf-8",
    )

    # Seed one scenario
    scenarios_dir.mkdir(parents=True, exist_ok=True)
    sc = Scenario(
        name="smoke_flow",
        app="com.example.app",
        platform="ios",
        steps=[
            ScenarioStep(
                action="tap",
                intent="open settings",
                locator=Locator(text="Settings", role="button"),
            )
        ],
    )
    save_scenario(sc, scenarios_dir / "smoke_flow.yaml")

    # Seed one run with a healed/S2 step + frame
    run_dir = runs_dir / "run_healed_01"
    writer = TraceWriter(run_dir)
    el0 = Element(
        index=0,
        role="button",
        text="Preferences",
        id="btn_prefs",
        frame=Frame(x=10, y=20, width=120, height=44),
    )
    el1 = Element(
        index=1,
        role="button",
        text="Back",
        frame=Frame(x=10, y=80, width=80, height=40),
    )
    writer.write_step(
        TraceStep(
            run_id="run_healed_01",
            step=1,
            goal="smoke_flow",
            platform="ios",
            serial="dev-1",
            image="frames/0001.jpg",
            context="Goal: smoke_flow\nElements: [0] Preferences, [1] Back",
            elements=[el0, el1],
            decision=StepDecision(
                source="s2",
                action=Action(kind="tap", target=0),
                done_probability=0.05,
                action_probabilities={"tap:0": 0.42, "scroll_down": 0.35},
                escalation_reason="replay_heal:step0",
                s2_reasoning="Settings was renamed to Preferences",
                latency_ms=420.0,
            ),
            current_app="com.example.app",
        ),
        b"\xff\xd8\xff\xe0FAKEJPEG",
    )
    writer.write_step(
        TraceStep(
            run_id="run_healed_01",
            step=2,
            goal="smoke_flow",
            platform="ios",
            serial="dev-1",
            image="frames/0002.jpg",
            context="Goal: smoke_flow\nElements: [1] Back",
            elements=[el1],
            decision=StepDecision(
                source="s0",
                action=Action(kind="done"),
                latency_ms=12.0,
            ),
            current_app="com.example.app",
        ),
        b"\xff\xd8\xff\xe0FAKEJPEG2",
    )
    writer.write_meta(
        RunResult(
            run_id="run_healed_01",
            goal="smoke_flow",
            mode="replay",
            succeeded=True,
            status="healed",
            stop_reason="done",
            steps=2,
            s0_steps=1,
            s1_steps=0,
            s2_steps=1,
            healed_steps=1,
        )
    )

    settings = StudioSettings(
        workspace_dir=tmp_path,
        scenarios_dir=scenarios_dir,
        runs_dir=runs_dir,
        rein_url="http://127.0.0.1:1",  # unreachable on purpose for offline unit test
        weigh_url="http://127.0.0.1:1",
        weigh_dir=weigh_dir,
        user_models_dir=tmp_path / "user-models",
    )
    app = create_app(settings)
    return settings, TestClient(app)


def test_static_frontend_and_status(tmp_path: Path) -> None:
    _, client = _seed_workspace(tmp_path)

    resp = client.get("/legacy")
    assert resp.status_code == 200
    assert "autocruise studio" in resp.text

    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200

    st = client.get("/api/status").json()
    assert st["rein"]["ok"] is False
    assert st["weigh"]["ok"] is False
    assert "配信開始" in st["deny_words"]
    assert st["active_job"] is None


def test_scenarios_crud_and_compile(tmp_path: Path) -> None:
    _, client = _seed_workspace(tmp_path)

    items = client.get("/api/scenarios").json()
    assert len(items) == 1
    assert items[0]["file"] == "smoke_flow.yaml"
    assert items[0]["latest_run"]["status"] == "recovered"
    assert items[0]["lint"] == {"strong": 0, "medium": 1, "weak": 0}

    detail = client.get("/api/scenarios/smoke_flow.yaml").json()
    sc = detail["scenario"]
    sc["vars"] = {"env": "staging"}
    put_res = client.put("/api/scenarios/smoke_flow.yaml", json=sc)
    assert put_res.status_code == 200

    reloaded = client.get("/api/scenarios/smoke_flow.yaml").json()
    assert reloaded["scenario"]["vars"] == {"env": "staging"}

    # Compile from seeded run
    comp = client.post(
        "/api/scenarios/compile",
        json={"name": "compiled_flow", "app": "com.example.app", "run_paths": ["run_healed_01"]},
    )
    assert comp.status_code == 200
    assert comp.json()["file"] == "compiled_flow.yaml"
    assert comp.json()["steps"] == 2

    # Path traversal blocked
    assert client.get("/api/scenarios/..%2Fetc%2Fpasswd").status_code in (400, 404)

    # Missing-ID report API (JSON + HTML + Markdown)
    rep = client.get("/api/scenarios/smoke_flow.yaml/missing-ids")
    assert rep.status_code == 200
    assert rep.json()["recommended_count"] == 1
    rep_html = client.get("/api/scenarios/smoke_flow.yaml/missing-ids/export?format=html")
    assert rep_html.status_code == 200
    assert "ID 未設定レポート" in rep_html.text
    rep_md = client.get("/api/scenarios/smoke_flow.yaml/missing-ids/export?format=md")
    assert rep_md.status_code == 200
    assert "# ID 未設定レポート" in rep_md.text


def test_runs_inspector_and_frame_serving(tmp_path: Path) -> None:
    _, client = _seed_workspace(tmp_path)

    runs = client.get("/api/runs").json()
    assert len(runs) == 1
    assert runs[0]["run_id"] == "run_healed_01"
    assert runs[0]["status"] == "recovered"

    steps_resp = client.get("/api/runs/run_healed_01/steps")
    assert steps_resp.status_code == 200
    steps = steps_resp.json()["steps"]
    assert len(steps) == 2
    assert steps[0]["decision"]["source"] == "s2"

    frame_resp = client.get("/api/runs/run_healed_01/frames/0001.jpg")
    assert frame_resp.status_code == 200
    assert frame_resp.content.startswith(b"\xff\xd8\xff\xe0")


def test_heals_review_and_patch_scenario(tmp_path: Path) -> None:
    settings, client = _seed_workspace(tmp_path)

    heals = client.get("/api/heals").json()
    assert len(heals) == 1
    key = heals[0]["key"]
    assert heals[0]["review_status"] == "pending"

    # Approve
    r1 = client.post("/api/heals/action", json={"key": key, "decision": "approved"})
    assert r1.status_code == 200
    assert r1.json()["review_status"] == "approved"

    # Patch scenario step 0 locator from healed step's target element ("Preferences")
    r2 = client.post(
        "/api/heals/action",
        json={
            "key": key,
            "decision": "patched",
            "scenario_name": "smoke_flow.yaml",
            "step_index": 0,
        },
    )
    assert r2.status_code == 200
    assert r2.json()["patched"] == "smoke_flow.yaml"

    patched_sc = load_scenario(settings.scenarios_dir / "smoke_flow.yaml")
    assert patched_sc.steps[0].locator is not None
    assert patched_sc.steps[0].locator.text == "Preferences"
    assert patched_sc.steps[0].locator.id == "btn_prefs"


def test_flywheel_summary_and_export(tmp_path: Path) -> None:
    _, client = _seed_workspace(tmp_path)

    fw = client.get("/api/flywheel").json()
    assert fw["runs_total"] == 1
    assert fw["weigh_dir_configured"] is True
    assert len(fw["local_weigh_models"]) == 1
    assert fw["local_weigh_models"][0]["name"] == "weigh-2b-test"
    assert fw["label_counts"]["tap"] == 1
    assert fw["label_counts"]["done"] == 1

    exp = client.post(
        "/api/flywheel/export",
        json={"out_name": "test_export.jsonl", "source_filter": "all", "only_succeeded": True},
    )
    assert exp.status_code == 200
    assert exp.json()["exported"] >= 1
    assert Path(exp.json()["out_path"]).is_file()


def test_live_act_deny_list_blocks_dangerous_tap(tmp_path: Path) -> None:
    _, client = _seed_workspace(tmp_path)

    resp = client.post(
        "/api/device/act",
        json={
            "action": {"kind": "tap", "target": 0},
            "elements": [{"index": 0, "role": "button", "text": "配信開始する"}],
            "force": False,
        },
    )
    assert resp.status_code == 400
    assert "deny list" in resp.json()["detail"].lower()


def test_user_model_and_project_training_default(tmp_path: Path) -> None:
    from unittest.mock import patch

    settings, client = _seed_workspace(tmp_path)
    settings.weigh_model = "my-calibrated"
    model = settings.user_models_dir / settings.weigh_model
    model.mkdir(parents=True)
    (model / "weigh.json").write_text(json.dumps({"name": settings.weigh_model}))
    fw = client.get("/api/flywheel").json()
    assert fw["weigh_model"] == "my-calibrated"
    assert any(m["scope"] == "user" and m["dir"] == str(model.resolve()) for m in fw["local_weigh_models"])
    with patch("autocruise.studio.routes_flywheel.threading") as worker:
        result = client.post("/api/flywheel/train", json={"train_jsonl": "train.jsonl"})
        assert result.status_code == 200
        assert " --model my-calibrated " in result.json()["cmd"]
        worker.Thread.return_value.start.assert_called_once()


def test_replay_respects_configured_weigh_model() -> None:
    from autocruise.cli.main import _build_parser
    from autocruise.project.config import AutocruiseConfig

    parser = _build_parser(AutocruiseConfig(weigh_model="custom"))
    assert parser.parse_args(["run", "demo.yaml"]).weigh_model == "custom"
    assert parser.parse_args(["run", "demo.yaml", "--weigh-model", "other"]).weigh_model == "other"


def test_repair_keeps_includes_and_maps_expanded_indices(tmp_path):
    settings, client = _seed_workspace(tmp_path)
    key = client.get("/api/heals").json()[0]["key"]
    path = settings.scenarios_dir / "parent.yaml"
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows/smoke_flow.yaml").write_text("name: smoke\nsteps: [{back: {}}]")
    original = """name: parent
steps:
  - include: smoke_flow
  - tap:
      id: old
    # Keep this comment
    intent: Edit settings
"""
    path.write_text(original)
    request = {"key": key, "decision": "patched", "scenario_name": path.name, "step_index": 0}
    assert client.post("/api/heals/action", json=request).status_code == 400
    assert path.read_text() == original
    assert client.get("/api/heals").json()[0]["review_status"] == "pending"
    request["step_index"] = 1
    assert client.post("/api/heals/action", json=request).status_code == 200
    assert "# Keep this comment" in path.read_text()
    raw = load_scenario(path, expand=False)
    assert raw.steps[0].include == "smoke_flow"
    assert raw.steps[1].locator.id == "btn_prefs"


def test_studio_source_and_form_roundtrip(tmp_path):
    settings, client = _seed_workspace(tmp_path)
    raw = """name: Check account
handlers: []
steps:
  - tap: {text: On} # YAML 1.2
  - expect:
      visible: {text: Yes}
      for: 1s
      timeout: 3s
"""
    url = "/api/scenarios/check.yaml"
    assert client.put(url + "/source", json={"raw": raw}).status_code == 200
    data = client.get(url).json()["scenario"]
    assert data["steps"][1]["condition"]["for"] == "1s"
    data["name"] = "New name"
    result = client.put(url, json=data)
    assert result.status_code == 200, result.text
    p = settings.scenarios_dir / "check.yaml"
    assert "# YAML 1.2" in p.read_text()
    assert load_scenario(p).steps[0].locator.text == "On"
    assert client.put(url + "/source", json={"raw": raw.replace("text: On", "txet: On")}).status_code == 400
    assert load_scenario(p).name == "New name"
