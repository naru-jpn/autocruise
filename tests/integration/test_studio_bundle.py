"""Run unchanged against a checkout and against an isolated installed wheel."""

import re

from fastapi.testclient import TestClient

from autocruise.studio import StudioSettings, create_app
from autocruise.studio import app as studio


def test_workbench_and_api_share_one_origin(tmp_path):
    settings = StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs")
    with TestClient(create_app(settings)) as client:
        page = client.get("/").raise_for_status()
        assert '<div id="root">' in page.text
        assert page.headers["cache-control"] == "no-cache"
        urls = re.findall(r'(?:src|href)="([^"]+)"', page.text)
        assert {url.rsplit(".", 1)[-1] for url in urls} == {"css", "js", "svg"}
        for url in urls:
            assert re.fullmatch(r"/assets/[\w-]+-[\w-]+\.(js|css|svg)", url)
            response = client.get(url).raise_for_status()
            assert "immutable" in response.headers["cache-control"]
            assert response.content
            media = {"js": "javascript", "css": "text/css", "svg": "image/svg+xml"}[url.rsplit(".", 1)[-1]]
            assert media in response.headers["content-type"]
            assert "Run sample" not in response.text
        assert (studio.WORKBENCH_DIR / "THIRD_PARTY_LICENSES.md").is_file()
        assert client.get("/assets/unknown.js").status_code == 404
        assert client.get("/api/v1/unknown").status_code == 404
        assert client.get("/api/v1/project").status_code == 401
        token = client.get("/api/v1/bootstrap", headers={"X-Studio": "workbench"}).json()["token"]
        project = client.get("/api/v1/project", headers={"Authorization": f"Bearer {token}"})
        assert project.json()["name"] == tmp_path.name
        assert project.headers["cache-control"] == "no-store"
        assert "/static/app.js" in client.get("/legacy").text
        assert client.get("/static/app.js").status_code == 200


def test_missing_assets_leave_api_available(tmp_path, monkeypatch):
    monkeypatch.setattr(studio, "WORKBENCH_DIR", tmp_path / "missing")
    with TestClient(
        create_app(StudioSettings(tmp_path, tmp_path / "scenarios", tmp_path / "runs"))
    ) as client:
        response = client.get("/")
        assert response.status_code == 503
        assert "npm --prefix studio run bundle" in response.text
        assert client.get("/api/v1/project").status_code == 401
