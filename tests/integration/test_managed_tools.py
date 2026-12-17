"""Isolated installations and process ownership. No real device, Git or MLX required."""

import hashlib
import io
import json
import os
import socket
import sys
import tarfile
import time
from pathlib import Path

import httpx
import pytest

from autocruise.cli.main import main
from autocruise.devices.rein import ReinClient
from autocruise.project.config import load_config
from autocruise.tools import MODELS, URLS, busy, executable, install, installed, lock, root, runtime

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Managed tools use process locks")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTOCRUISE_TOOLS_HOME", str(tmp_path / "tools"))
    monkeypatch.delenv("AUTOCRUISE_AUTOSTART", raising=False)
    monkeypatch.delenv("REIN_URL", raising=False)


def archive(tmp_path, script=None, extra=None):
    path = tmp_path / install.archive_name()
    info = json.dumps({"build": "embedded", "version": install.REIN_VERSION, "commit": install.REIN_REV})
    files = {
        "rein": script or f"#!/bin/sh\necho '{info}'\n",
        "LICENSE": "license",
        "THIRD_PARTY_NOTICES.md": "notices",
    }
    if extra:
        files[extra] = "unexpected"
    with tarfile.open(path, "w:gz") as tar:
        for name, text in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(text.encode())
            tar.addfile(item, io.BytesIO(text.encode()))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / "checksums.txt").write_text(f"{digest}  {path.name}\n")
    return path


def test_explicit_install_and_remove(tmp_path, monkeypatch):
    path = archive(tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert main(["setup", "--rein-archive", str(path)]) == 1
    assert not root().exists()
    assert main(["setup", "--rein-archive", str(path), "--yes"]) == 0
    info = installed("rein")
    assert main(["setup", "--device", "--yes"]) == 0
    assert installed("rein") == info
    external = tmp_path / "rein"
    external.write_text("external")
    with lock("rein", "users", shared=True):
        assert main(["uninstall", "--yes"]) == 1
        assert executable("rein", info).exists()
    assert main(["uninstall", "--yes"]) == 0
    assert main(["uninstall", "--device", "--yes"]) == 0
    assert not executable("rein", info).exists()
    assert external.read_text() == "external"


def test_invalid_update_preserves_previous_install(tmp_path):
    path = archive(tmp_path)
    install.change("rein", archive=path)
    old = installed("rein")
    path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="checksum"):
        install.change("rein", archive=path)
    with pytest.raises(ValueError, match="contents"):
        install.change("rein", archive=archive(tmp_path, extra="../outside"))
    assert not (tmp_path / "outside").exists()
    assert installed("rein") == old
    assert len(list(root().glob("rein-*"))) == 1


def test_never_remove_unmanaged_directory(tmp_path):
    root().mkdir()
    target = tmp_path / "project"
    target.mkdir()
    (target / ".managed").touch()
    (root() / "rein.json").write_text(json.dumps({"dir": "../project", "revision": install.REIN_REV}))
    assert main(["uninstall", "--device", "--yes"]) == 1
    assert target.exists()


def test_ai_preset_and_project_override(monkeypatch):
    def fake(folder, model):
        (folder / "bin").mkdir(parents=True)
        (folder / "bin/weigh").touch()
        return {"model": model, "revision": install.WEIGH_REV}

    monkeypatch.setattr(install, "install_weigh", fake)
    assert main(["setup", "--model", MODELS[1], "--yes"]) == 0
    assert load_config().weigh_model == MODELS[1]
    Path("autocruise.toml").write_text(f'[project]\nweigh_model="{MODELS[0]}"')
    assert load_config().weigh_model == MODELS[0]
    assert main(["uninstall", "--ai", "--yes"]) == 0


def test_external_and_opt_out_never_launch(tmp_path, monkeypatch):
    install.change("rein", archive=archive(tmp_path))
    probes = []
    monkeypatch.setattr(runtime, "launch", lambda *a: pytest.fail("started a process"))
    monkeypatch.setattr(runtime, "ready", lambda *a: probes.append(a) or True)
    with runtime.lifecycle():
        runtime.ensure("rein", "http://127.0.0.1:9991")
        assert not probes
        runtime.ensure("rein", URLS["rein"])
        assert len(probes) == 1
        assert not busy("rein", "users")
        monkeypatch.setenv("AUTOCRUISE_AUTOSTART", "0")
        runtime.ensure("rein", URLS["rein"])
        assert len(probes) == 1


@pytest.mark.parametrize("payload", [{"data": [{"id": "other"}]}, {"error": "wrong service"}])
def test_unrelated_listener_rejected(monkeypatch, payload):
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *a, **k: httpx.Response(200, json=payload, request=httpx.Request("GET", "http://localhost")),
    )
    with pytest.raises(runtime.ServiceError):
        runtime.ready("weigh", URLS["weigh"], model=MODELS[0])


def test_doctor_and_demo_leave_tools_stopped(tmp_path, monkeypatch, capsys):
    install.change("rein", archive=archive(tmp_path))
    monkeypatch.setattr(runtime, "launch", lambda *a: pytest.fail("started a process"))

    def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.Client, "get", offline)
    assert main(["doctor", "--json"]) == 0
    assert "Standby" in capsys.readouterr().out
    assert main(["demo", "--init-only", "--dir", str(tmp_path / "library")]) == 0


def test_two_clients_release_one_server(tmp_path, monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    monkeypatch.setitem(URLS, "rein", url)
    install.change("rein", archive=archive(tmp_path))
    binary = executable("rein", installed("rein"))
    binary.write_text(f"""#!{sys.executable}
from http.server import BaseHTTPRequestHandler,HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{{"value":[]}}')
HTTPServer(("127.0.0.1",{port}),Handler).serve_forever()
""")
    with runtime.lifecycle():
        with ReinClient(url) as client:
            assert client.list_devices() == []
        with runtime.lifecycle():
            runtime.ensure("rein", url)
            assert busy("rein", "running")
        assert busy("rein", "users")
        assert runtime.ready("rein", url)
    deadline = time.monotonic() + 6
    while busy("rein", "running") and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not busy("rein", "running")
    assert not runtime.ready("rein", url)
