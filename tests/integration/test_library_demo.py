"""The local demo exercises the same replay and inspection paths as a phone."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autocruise.cli.main import main
from autocruise.demo import open_demo
from autocruise.demo.library import DEVICE, Library
from autocruise.devices.rein import ReinClient
from autocruise.studio import StudioSettings, create_app
from autocruise.studio.services.documents import revision


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Demo attempted a real device connection")

    monkeypatch.setattr(ReinClient, "__init__", forbidden)
    monkeypatch.setenv("REIN_URL", "http://127.0.0.1:1")


def test_demo_is_separate_and_preserves_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["demo", "--dir", "example", "--init-only"]) == 0
    assert not (tmp_path / "autocruise.toml").exists()
    source = tmp_path / "example/scenarios/01-save.yaml"
    source.write_text("# user draft\n")
    assert main(["demo", "--dir", "example", "--init-only"]) == 0
    assert source.read_text() == "# user draft\n"
    assert main(["init", "own"]) == 0
    assert main(["demo", "--dir", "own", "--init-only"]) == 1
    assert not list(Path("own/scenarios").iterdir())


def test_replay_every_sample_and_diagnose_failure(tmp_path, monkeypatch, capsys):
    root = open_demo(tmp_path / "example")
    monkeypatch.chdir(root)
    assert main(["doctor"]) == 0
    capsys.readouterr()
    assert main(["run", "--json"]) == 0
    results = json.loads(capsys.readouterr().out)["results"]
    assert len(results) == 2
    for result in results:
        assert result["status"] == "passed" and not result["ai"]["calls"]
        trace = Path(result["trace_path"])
        steps = [json.loads(line) for line in trace.read_text().splitlines()]
        assert all(step["platform"] == "demo" and (trace.parent / step["image"]).is_file() for step in steps)
    source = Path("scenarios/01-save.yaml")
    source.write_text(source.read_text().replace("Saved to reading list", "Not the expected text"))
    assert main(["run", str(source), "--step-wait", "0.1", "--json"]) == 1
    failure = json.loads(capsys.readouterr().out)["results"][0]["failure"]
    assert (failure["code"], failure["source_step"]) == ("expect_failed", 3)
    assert "Not the expected text" in failure["message"]
    assert "Timeout: 0.1s" in failure["message"]
    assert "assert_failed" not in failure["message"] and "review" not in failure["message"]


def test_search_paging_and_reset():
    library = Library()

    def tap(key):
        el = next(e for e in library.observe(DEVICE, 1).elements if e.id == key)
        library.send_gesture(DEVICE.serial, el.frame.center, None, 0)

    library.send_gesture(DEVICE.serial, (100, 500), (100, 240), 300)
    tap("book-soundings")
    tap("back")
    tap("search")
    tap("key-o")
    tap("key-r")
    tap("done")
    assert [e.text for e in library.observe(DEVICE, 1).elements if e.id.startswith("book-")] == ["Orbit"]
    tap("book-orbit")
    library.reset()
    tap("book-passage")


def test_demo_studio_uses_local_inspector(tmp_path):
    root = open_demo(tmp_path / "sample")
    app = create_app(StudioSettings(root, root / "scenarios", root / ".autocruise/runs", demo=True))
    with TestClient(app) as c:
        token = c.get("/api/v1/bootstrap", headers={"X-Studio": "workbench"}).json()["token"]
        c.headers["Authorization"] = "Bearer " + token
        assert c.get("/api/v1/project").json()["demo"]
        assert c.get("/api/v1/devices").json() == [DEVICE.model_dump()]
        assert c.get("/api/devices").status_code == 404
        ticket = c.post("/api/v1/selections", json={"kind": "device", "target": "library"}).json()
        screen = c.post("/api/v1/observations", json={**ticket, "serial": "library"}).json()
        assert screen["image"] and any(el["id"] == "book-passage" for el in screen["elements"])
        assert c.post("/api/v1/selections", json={"kind": "device", "target": "phone"}).status_code == 404

        path = "scenarios/01-save.yaml"
        body = {"path": path, "revision": revision((root / path).read_bytes()), "mode": "run"}
        base = "/api/v1/sessions"
        session = c.post(base, json=body).raise_for_status().json()
        url = base + "/" + session["latest"]["session_id"]
        c.get(url + "/events").raise_for_status()
        first = c.get(url + "/steps/0/frame").raise_for_status()
        second = c.get(url + "/steps/1/frame").raise_for_status()
        assert first.content != second.content
        assert c.get(url + "/steps/3/frame").status_code == 404
        next_session = c.post(base, json=body).raise_for_status().json()
        assert c.get(url + "/steps/0/frame").status_code == 404
        c.get(base + "/" + next_session["latest"]["session_id"] + "/events").raise_for_status()
