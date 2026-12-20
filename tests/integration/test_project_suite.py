"""Unit tests for Pattern A Project workspace, Suite, JSON Schema, env vars, and multi-project Studio."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from autocruise.cli.main import main as cli_main
from autocruise.project.config import load_config
from autocruise.project.workspace import (
    init_project,
    load_project_registry,
    register_project,
    resolve_project_paths,
)
from autocruise.scenarios.loader import save_scenario
from autocruise.scenarios.models import Locator, Scenario, ScenarioStep
from autocruise.scenarios.suite import (
    Suite,
    load_suite,
    resolve_suite_scenarios,
    save_suite,
)
from autocruise.studio import StudioSettings, create_app


def test_init_project_manifest_and_cli_schema(tmp_path: Path) -> None:
    proj_dir = tmp_path / "my-app" / "e2e"
    assert cli_main(["init", str(proj_dir), "--name", "my-app", "--app", "com.example.myapp"]) == 0
    assert (proj_dir / "autocruise.toml").is_file()
    assert {p.name for p in proj_dir.iterdir()} == {"scenarios", ".gitignore", "autocruise.toml"}
    assert (proj_dir / "scenarios").is_dir()
    assert ".autocruise/" in (proj_dir / ".gitignore").read_text(encoding="utf-8")

    cfg = load_config(proj_dir / "autocruise.toml")
    assert cfg.project_name == "my-app"
    assert cfg.app == "com.example.myapp"
    assert cfg.models_dir == ".autocruise/models"
    paths = resolve_project_paths(proj_dir, cfg)
    assert paths.baselines_dir == (proj_dir / "baselines").resolve()

    # JSON Schema export
    sc_schema = tmp_path / "scenario.schema.json"
    su_schema = tmp_path / "suite.schema.json"
    assert cli_main(["schema", "--target", "scenario", "-o", str(sc_schema)]) == 0
    assert cli_main(["schema", "--target", "suite", "-o", str(su_schema)]) == 0
    assert "handlers" in json.loads(sc_schema.read_text(encoding="utf-8"))["properties"]
    assert "scenarios" in json.loads(su_schema.read_text(encoding="utf-8"))["properties"]


def test_env_var_substitution_and_suite_resolution(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AUTOCRUISE_TEST_SECRET", "s3cr3t_pw")
    sc = Scenario(
        name="login",
        steps=[
            ScenarioStep(
                action="type",
                secret="AUTOCRUISE_TEST_SECRET",
                locator=Locator(id="password_field"),
            )
        ],
    )
    resolved = sc.with_vars()
    assert resolved.steps[0].text is None
    assert "s3cr3t_pw" not in resolved.model_dump_json()

    save_scenario(sc, tmp_path / "scenarios" / "login.yaml")
    suite = Suite(
        name="ci-smoke",
        profile="staging",
        ai_assert="off",
        strict_locators=True,
        retries=1,
        scenarios=["scenarios/*.yaml"],
    )
    suite_path = tmp_path / "suites" / "ci-smoke.yaml"
    save_suite(suite, suite_path)
    loaded = load_suite(suite_path)
    assert loaded.name == "ci-smoke"
    assert loaded.retries == 1
    matched = resolve_suite_scenarios(loaded, base_dir=tmp_path)
    assert [p.name for p in matched] == ["login.yaml"]


def test_multi_project_studio_switcher_and_per_project_lora(tmp_path: Path) -> None:
    proj_a = init_project(tmp_path / "app-a" / "e2e", name="app-a", app="com.org.appa")
    proj_b = init_project(tmp_path / "app-b" / "e2e", name="app-b", app="com.org.appb")

    save_scenario(
        Scenario(name="a_smoke", steps=[ScenarioStep(action="back")]), proj_a / "scenarios" / "a_smoke.yaml"
    )
    save_scenario(
        Scenario(name="b_smoke", steps=[ScenarioStep(action="back")]), proj_b / "scenarios" / "b_smoke.yaml"
    )

    # Project-local LoRA inside app-a/.autocruise/models/
    lora_dir = proj_a / ".autocruise" / "models" / "appa-v1"
    lora_dir.mkdir(parents=True)
    (lora_dir / "weigh.json").write_text(
        json.dumps({"name": "appa-v1", "base_model": "Qwen/Qwen3.5-2B", "adapter": "adapter.safetensors"}),
        encoding="utf-8",
    )

    reg_path = tmp_path / "projects.toml"
    register_project(proj_a, registry_path=reg_path)
    assert len(load_project_registry(reg_path)) == 1

    paths_a = resolve_project_paths(proj_a)
    app = create_app(
        StudioSettings(
            workspace_dir=paths_a.root,
            scenarios_dir=paths_a.scenarios_dir,
            runs_dir=paths_a.runs_dir,
            models_dir=paths_a.models_dir,
            baselines_dir=paths_a.baselines_dir,
            project_name="app-a",
            registry_path=reg_path,
            rein_url="http://127.0.0.1:1",
            weigh_url="http://127.0.0.1:1",
        )
    )
    client = TestClient(app)

    # Project A sees its own scenario and project-scoped LoRA
    assert [s["name"] for s in client.get("/api/scenarios").json()] == ["a_smoke"]
    fw_a = client.get("/api/flywheel").json()
    assert len(fw_a["local_weigh_models"]) == 1
    assert fw_a["local_weigh_models"][0]["scope"] == "project"
    assert fw_a["local_weigh_models"][0]["name"] == "appa-v1"

    # Register & hot-switch to Project B
    reg_res = client.post("/api/projects/register", json={"path": str(proj_b), "select": True})
    assert reg_res.status_code == 200
    assert [s["name"] for s in client.get("/api/scenarios").json()] == ["b_smoke"]

    # Project B has isolated models (does NOT leak app-a's LoRA!)
    fw_b = client.get("/api/flywheel").json()
    assert fw_b["local_weigh_models"] == []

    # Switch back to Project A
    sel_res = client.post("/api/projects/select", json={"path": str(proj_a)})
    assert sel_res.status_code == 200
    assert sel_res.json()["current"]["name"] == "app-a"
    assert [s["name"] for s in client.get("/api/scenarios").json()] == ["a_smoke"]


def test_suite_yaml_unquoted_off_on_coercion(tmp_path: Path) -> None:
    p = tmp_path / "suites" / "unquoted.yaml"
    p.parent.mkdir(parents=True)
    p.write_text(
        "name: unquoted-bool-test\nai_assert: off\ntimeout: 2.5s\nscenarios:\n  - scenarios/*.yaml\n",
        encoding="utf-8",
    )
    loaded = load_suite(p)
    assert loaded.ai_assert == "off"
    assert loaded.timeout == "2.5s"


def test_init_example_preserves_existing_scenario(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["init", ".", "--example", "--app", "com.example.tasks"]) == 0
    path = tmp_path / "scenarios/01-smoke.yaml"
    assert "app: com.example.tasks" in path.read_text()
    assert cli_main(["lint", "--strict"]) == 0
    path.write_text("# user changes")
    assert cli_main(["init", ".", "--example"]) == 0
    assert path.read_text() == "# user changes"


def test_init_example_without_app(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["init", ".", "--example"]) == 0
    assert "app:" not in Path("scenarios/01-smoke.yaml").read_text()
    assert cli_main(["lint", "--strict"]) == 0
