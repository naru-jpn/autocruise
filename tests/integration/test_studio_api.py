"""Exercise the same mounted API, headers and wire types as Workbench."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from autocruise.core.models import RunResult
from autocruise.studio import StudioSettings, create_app
from autocruise.studio.services import runs

BASE = "/api/v1"
TEXT = "name: Profile\nsteps:\n  - tap: { id: profile }\n"
PATH = "scenarios/auth/profile.yaml"
URL = f"{BASE}/documents/{PATH}"


@pytest.fixture
def client(tmp_path):
    settings = StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs", rein_token="never-send")
    app = create_app(settings)
    path = tmp_path / PATH
    path.parent.mkdir()
    path.write_text(TEXT)
    with TestClient(app) as browser:
        token = browser.get(BASE + "/bootstrap", headers={"x-studio": "workbench"}).json()["token"]
        browser.headers["Authorization"] = "Bearer " + token
        yield browser


def test_local_boundary(client):
    for headers in [
        {"Origin": "https://example.org"},
        {"Host": "example.org"},
        {"Sec-Fetch-Site": "cross-site"},
    ]:
        response = client.get(BASE + "/project", headers=headers)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"
    assert client.get(BASE + "/bootstrap").status_code == 422
    response = client.get(BASE + "/project")
    assert "never-send" not in response.text
    assert response.headers["cache-control"] == "no-store"
    client.headers.pop("Authorization")
    assert client.get(BASE + "/project").status_code == 401
    assert client.get("/api/scenarios").status_code == 200


def test_nested_tree_and_invalid_source(client, tmp_path, monkeypatch):
    from autocruise.studio.services import documents

    (tmp_path / PATH).write_text("steps: [\n")
    with monkeypatch.context() as patch:
        patch.setattr(documents, "load_scenario", lambda *args, **kw: pytest.fail("unexpected parse"))
        assert client.get(BASE + "/project/tree").json() == [{"kind": "scenario", "path": PATH}]
    result = client.get(URL).json()
    assert result["source"] == "steps: [\n"
    assert result["diagnostics"][0]["severity"] == "error"
    assert result["diagnostics"][0]["line"]
    analysis = client.post(BASE + "/documents/validate", json={"path": PATH, "source": TEXT}).json()
    assert analysis["step_count"] == 1
    assert (tmp_path / PATH).read_text() == "steps: [\n"
    assert client.get(URL.replace("profile", "missing")).status_code == 404


@pytest.mark.parametrize(
    ("path", "source", "kind"),
    [
        ("flows/entry.yml", "name: Start\nsteps:\n  - tap: {id: go}", "flow"),
        (
            "handlers/start.json",
            '{"name":"Alert","when":{"visible":{"id":"msg"}},"fail":"Unexpected"}',
            "handler",
        ),
        ("suites/all.yaml", "name: Smoke\nscenarios: [auth/profile.yaml]", "suite"),
        ("autocruise.toml", '[project]\nname="Demo"', "config"),
    ],
)
def test_document_types(client, tmp_path, path, source, kind):
    file = tmp_path / path
    file.parent.mkdir(exist_ok=True)
    file.write_text(source)
    doc = client.get(BASE + "/documents/" + path).json()
    assert doc["kind"] == kind
    assert not doc["diagnostics"]
    assert doc["source"] == source


def test_conditional_save(client, tmp_path):
    original = client.get(URL)
    etag = original.headers["etag"]
    assert etag == '"' + original.json()["revision"] + '"'
    headers = {"If-Match": etag}
    assert client.put(URL, json={"source": TEXT}).status_code == 428
    bad = client.put(URL, json={"source": "name: missing steps"}, headers=headers)
    assert bad.status_code == 422
    assert bad.json()["error"]["diagnostics"]
    assert (tmp_path / PATH).read_text() == TEXT
    (tmp_path / PATH).chmod(0o640)
    text = "# hello\r\n" + TEXT
    saved = client.put(URL, json={"source": text}, headers=headers)
    assert saved.status_code == 200
    assert saved.headers["etag"] != etag
    assert (tmp_path / PATH).read_bytes() == text.encode()
    assert (tmp_path / PATH).stat().st_mode & 0o777 == 0o640
    (tmp_path / PATH).write_text("external change")
    conflict = client.put(URL, json={"source": TEXT}, headers={"If-Match": saved.headers["etag"]})
    assert conflict.status_code == 412
    assert conflict.json()["error"]["code"] == "document_conflict"
    assert (tmp_path / PATH).read_text() == "external change"
    (tmp_path / PATH).unlink()
    assert client.put(URL, json={"source": TEXT}, headers=headers).status_code == 404
    assert not (tmp_path / PATH).exists()


def test_concurrent_saves(client):
    headers = {"If-Match": client.get(URL).headers["etag"]}

    def save(n):
        return client.put(URL, json={"source": TEXT + f"# {n}"}, headers=headers).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, [1, 2])) == [200, 412]


def test_reject_unsupported_files_and_links(client, tmp_path):
    (tmp_path / "scenarios/link.yaml").symlink_to(tmp_path.parent / "other.yaml")
    for path in ["scenarios/link.yaml", "other.json", "scenarios/a.py", "scenarios/%2e%2e/foo.yaml"]:
        r = client.get(BASE + "/documents/" + path)
        assert r.status_code == 403
    assert "link.yaml" not in client.get(BASE + "/project/tree").text
    r = client.post(BASE + "/documents/validate", json={"path": PATH, "source": TEXT, "extra": "sensitive"})
    assert r.status_code == 422
    assert "sensitive" not in r.text


def test_run_pages_only_parse_requested_entries(client, tmp_path, monkeypatch):
    for i in range(5):
        folder = tmp_path / "runs" / "suite" / str(i)
        folder.mkdir(parents=True)
        trace = folder / "trace.jsonl"
        trace.touch()
        os.utime(trace, (1000 + i, 1000 + i))
        meta = RunResult(
            run_id=str(i),
            goal="Demo",
            mode="replay",
            succeeded=False,
            status="failed",
            stop_reason="timeout",
            steps=3,
        )
        (folder / "meta.json").write_text(meta.model_dump_json())
    original = runs.summarize_trace
    visited = []

    def observe(folder: Path, trace: Path):
        visited.append(trace.parent.name)
        return original(folder, trace)

    monkeypatch.setattr(runs, "summarize_trace", observe)
    page = client.get(BASE + "/runs?limit=2").json()
    assert visited == ["4", "3"]
    assert page["items"][0]["status"] == "failed"
    assert page["next_offset"] == 2
    assert client.get(BASE + "/runs?offset=2").json()["next_offset"] is None
    assert client.get(BASE + "/runs?limit=101").status_code == 422


def test_project_is_fixed_and_token_scoped_to_instance(client, tmp_path):
    other = tmp_path / "second"
    other.mkdir()
    app = create_app(StudioSettings(other, other / "scenarios", other / "runs"))
    with TestClient(app) as second:
        assert (
            second.get(
                BASE + "/project", headers={"Authorization": client.headers["Authorization"]}
            ).status_code
            == 401
        )
    schema = client.get(BASE + "/openapi.json").json()
    assert "/projects/select" not in schema["paths"]
    put = schema["paths"]["/documents/{path}"]["put"]
    assert any(p["name"] == "if-match" and p["required"] for p in put["parameters"])
    assert "ETag" in put["responses"]["200"]["headers"]


def test_proxy_origin_and_configured_folders(tmp_path):
    (tmp_path / "autocruise.toml").write_text('[project]\nname="Demo"\nflows_dir="library"\n')
    (tmp_path / "library").mkdir()
    (tmp_path / "library" / "setup.yaml").write_text(TEXT)
    app = create_app(StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs"))
    origin = "http://127.0.0.1:5173"
    with TestClient(app, base_url=origin, client=("127.0.0.1", 8765)) as browser:
        browser.headers["Origin"] = origin
        token = browser.get(BASE + "/bootstrap", headers={"x-studio": "workbench"}).json()["token"]
        browser.headers["Authorization"] = "Bearer " + token
        tree = browser.get(BASE + "/project/tree").json()
        assert {"path": "library/setup.yaml", "kind": "flow"} in tree
        draft = {"path": PATH, "source": "name: Demo\nsteps:\n  - include: setup"}
        assert browser.post(BASE + "/documents/validate", json=draft).json()["step_count"] == 1
        assert (
            browser.post(
                BASE + "/documents/validate", json=draft, headers={"Origin": "http://127.0.0.1:5174"}
            ).status_code
            == 403
        )


def test_failed_replace_preserves_file(client, tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("write failed")

    monkeypatch.setattr(Path, "replace", fail)
    response = client.put(
        URL, json={"source": TEXT + "# modified"}, headers={"If-Match": client.get(URL).headers["etag"]}
    )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "storage_error"
    path = tmp_path / PATH
    assert path.read_text() == TEXT
    assert list(path.parent.iterdir()) == [path]


def test_create_only_valid_definitions(client, tmp_path):
    url = BASE + "/documents/create"
    draft = {"path": "flows/auth/login.yaml", "source": TEXT}
    assert client.post(url, json=draft).status_code == 201
    assert client.post(url, json={**draft, "source": TEXT + "# new"}).status_code == 409
    assert (tmp_path / draft["path"]).read_text() == TEXT
    assert client.post(url, json={**draft, "path": "handlers/auth.yaml"}).status_code == 422
    assert not (tmp_path / "handlers/auth.yaml").exists()
    assert client.post(url, json={**draft, "path": "handlers/../auth.yaml"}).status_code == 403
    assert client.post(url, json={**draft, "path": "suites/test.yaml"}).status_code == 403
    new = {**draft, "path": "scenarios/recorded.yaml"}
    assert client.post(url, json=new).status_code == 201
    assert client.post(url, json=new).status_code == 409
    (tmp_path / "flows/logout.json").write_text("{}")
    assert client.post(url, json={**draft, "path": "flows/logout.yaml"}).status_code == 409
    handler = {
        "path": "handlers/error.yaml",
        "source": "name: Error\nwhen: {visible: {id: error}}\nfail: Stop\n",
    }
    assert client.post(url, json=handler).status_code == 201


def test_secret_warning_in_saved_flow(client, tmp_path, monkeypatch):
    monkeypatch.setenv("SAMPLE_SECRET", "never display this")
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows/login.yaml").write_text(
        "name: Login\nsteps:\n  - type: {into: focused, secret: SAMPLE_SECRET}\n"
    )
    response = client.post(
        BASE + "/documents/validate",
        json={"path": PATH, "source": "name: Entry\nsteps:\n  - include: login\n"},
    )
    assert "never display this" not in response.text
    assert "secret_input" in {d["code"] for d in response.json()["diagnostics"]}


def test_diagnostics_keep_real_union_branch_and_paths(client):
    source = "name: Test\nsteps:\n  - tap: {id: '', timeout: slow}\n  - scroll: left\n"
    issues = client.post(BASE + "/documents/validate", json={"path": PATH, "source": source}).json()[
        "diagnostics"
    ]
    assert {tuple(i["field"]) for i in issues} == {
        ("steps", 0, "tap", "id"),
        ("steps", 0, "tap", "timeout"),
        ("steps", 1, "scroll"),
    }
    assert {i["line"] for i in issues} == {3, 4}
    assert all(i["path"] == PATH for i in issues)


def test_nested_locations_and_arguments(client, tmp_path):
    flows = tmp_path / "flows"
    flows.mkdir()
    (flows / "parent.yaml").write_text("name: Parent\nsteps:\n  - include: child\n")
    child = flows / "child.yaml"
    child.write_text(
        "name: Child\ninputs: { account: {required: true} }\nsteps:\n  - type: {into: focused, text: '${acount}'}\n"
    )
    source = "name: Test\nsteps:\n  - include: parent\n  - include: missing\n"
    report = client.post(BASE + "/documents/validate", json={"path": PATH, "source": source}).json()
    issues = {i["code"]: i for i in report["diagnostics"]}
    assert issues["flow.not_found"]["path"] == PATH
    assert issues["flow.missing_input"]["path"] == "flows/parent.yaml"
    issue = issues["variable.undefined"]
    assert issue["path"] == "flows/child.yaml" and issue["replacement"] == "account"
    assert [r["path"] for r in issue["related"]] == ["flows/parent.yaml", PATH]
    child.write_text("name: Child\nsteps:\n  - include: parent\n")
    assert "flow.circular_reference" in client.get(BASE + "/analysis/flows/parent.yaml").text


def test_lint_location_is_authored_not_expanded(client, tmp_path):
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows/nav.yaml").write_text("name: Nav\nsteps:\n  - back: {}\n  - back: {}\n")
    source = "name: Test\nsteps:\n  - include: nav\n  - tap: {id: item,index: 0}\n"
    issues = client.post(BASE + "/documents/validate", json={"path": PATH, "source": source}).json()[
        "diagnostics"
    ]
    assert issues[-1]["code"] == "locator.positional"
    assert issues[-1]["field"] == ["steps", 1]
    assert "Step 2" in issues[-1]["message"]


def test_explicit_save_anyway_preserves_conflict_and_manifest_checks(client, tmp_path):
    original = client.get(URL)
    headers = {"If-Match": original.headers["etag"]}
    bad = {"source": "steps: [", "allow_invalid": True}
    assert client.put(URL, json={**bad, "allow_invalid": "false"}, headers=headers).status_code == 422
    saved = client.put(URL, json=bad, headers=headers)
    assert saved.status_code == 200 and saved.json()["diagnostics"][0]["severity"] == "error"
    assert client.put(URL, json=bad, headers=headers).status_code == 412
    assert client.post(BASE + "/documents/create", json={**bad, "path": "flows/new.yaml"}).status_code == 201
    assert client.post(BASE + "/documents/create", json={**bad, "path": "flows/new.yaml"}).status_code == 409
    config = tmp_path / "autocruise.toml"
    config.write_text('[project]\nname="Example"\n')
    url = BASE + "/documents/autocruise.toml"
    assert client.put(url, json=bad, headers={"If-Match": client.get(url).headers["etag"]}).status_code == 422
    assert "Example" in config.read_text()


def test_legacy_diagnostic_points_to_action(client):
    source = "name: Old\nsteps:\n  - action: tap\n    locator: {id: save}\n"
    result = client.post(BASE + "/documents/validate", json={"path": PATH, "source": source}).json()
    (issue,) = result["diagnostics"]
    assert issue["code"] == "legacy.step"
    assert issue["field"] == ["steps", 0, "action"] and issue["line"] == 3
    assert "docs/migration.md" in issue["message"]
