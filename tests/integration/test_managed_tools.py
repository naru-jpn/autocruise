"""Isolated installations and process ownership. No real device, Git or MLX required."""

import hashlib
import io
import json
import os
import socket
import sys
import tarfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from autocruise.cli.main import main
from autocruise.devices.rein import ReinClient
from autocruise.project.config import load_config
from autocruise.tools import MODELS, URLS, busy, executable, install, installed, lock, root, runtime, scrcpy

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Managed tools use process locks")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(install, "REIN_VERSION", "dev")
    monkeypatch.setattr(install, "REIN_SHA256", {})
    monkeypatch.setenv("AUTOCRUISE_TOOLS_HOME", str(tmp_path / "tools"))
    monkeypatch.delenv("AUTOCRUISE_AUTOSTART", raising=False)
    monkeypatch.delenv("REIN_URL", raising=False)
    monkeypatch.setattr(scrcpy, "DIGEST", hashlib.sha256(b"server").hexdigest())
    monkeypatch.setattr(httpx, "stream", fake_download)


@contextmanager
def fake_download(method, url, **kwargs):
    assert method == "GET" and url == scrcpy.URL
    yield httpx.Response(200, request=httpx.Request(method, url), content=b"server")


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
    install.REIN_SHA256[path.name] = digest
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


def test_add_capture_to_running_rein_and_repair(tmp_path, monkeypatch):
    install.change("rein", archive=archive(tmp_path))
    path = scrcpy.managed_server()
    info = installed("rein")
    path.unlink()
    with lock("rein", "users", shared=True), lock("rein", "running"):
        assert main(["setup", "--device", "--yes"]) == 0
        assert path.read_bytes() == b"server"
        path.write_bytes(b"damaged")
        assert scrcpy.managed_server() is None
        assert main(["setup", "--device", "--yes"]) == 0
        monkeypatch.setattr(httpx, "stream", lambda *a, **k: pytest.fail("unnecessary download"))
        assert main(["setup", "--device", "--yes"]) == 0
        assert scrcpy.managed_server() == path
        assert installed("rein") == info
    assert main(["uninstall", "--device", "--yes"]) == 0
    assert not path.exists()


def test_unverified_download_cannot_replace_install(tmp_path, monkeypatch):
    path = archive(tmp_path)
    install.change("rein", archive=path)
    old = installed("rein")
    original = scrcpy.managed_server()

    @contextmanager
    def bad_response(*args, **kwargs):
        yield httpx.Response(200, request=httpx.Request("GET", scrcpy.URL), content=b"unverified")

    monkeypatch.setattr(httpx, "stream", bad_response)
    with pytest.raises(ValueError, match="SHA-256"):
        install.change("rein", archive=path, update=True)
    assert installed("rein") == old
    assert scrcpy.managed_server() == original
    original.unlink()
    assert main(["setup", "--device", "--yes"]) == 1
    assert not original.exists()
    assert installed("rein") == old


def test_studio_prefers_explicit_server_and_skips_demo(tmp_path, monkeypatch):
    import uvicorn

    from autocruise import studio
    from autocruise.cli.commands import studio as command

    install.change("rein", archive=archive(tmp_path))
    seen = []
    monkeypatch.setattr(studio, "create_app", lambda settings: seen.append(settings.scrcpy_server))
    monkeypatch.setattr(command, "register_project", lambda *a, **kw: None)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: None)
    assert main(["studio"]) == 0
    override = tmp_path / "custom"
    assert main(["studio", "--scrcpy-server", str(override)]) == 0
    assert main(["demo", "--dir", str(tmp_path / "library")]) == 0
    assert seen == [scrcpy.managed_server(), override, None]


def test_macos_setup_explains_signing_without_running_it(monkeypatch, capsys):
    from autocruise.cli.commands import tools

    monkeypatch.setattr(tools.sys, "platform", "darwin")
    monkeypatch.setattr(tools, "change", lambda *args, **kwargs: "installed")
    assert main(["setup", "--device", "--yes"]) == 0
    output = capsys.readouterr().out
    assert "Apple development team ID" in output
    assert "autocruise rein setup ios --team ABCDE12345" in output
    assert "Simulator only: autocruise rein setup ios" in output
    assert "autocruise rein doctor ios" in output


def test_release_archive_requires_pinned_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "REIN_VERSION", "0.1.0")
    path = archive(tmp_path)
    install.REIN_SHA256.clear()
    with pytest.raises(ValueError, match="Missing release checksum"):
        install.get_archive(path, tmp_path)
    monkeypatch.setattr(install, "REIN_SHA256", {path.name: "0" * 64})
    with pytest.raises(ValueError, match="checksum mismatch"):
        install.get_archive(path, tmp_path)


def test_release_download_replaces_same_commit_dev_build(tmp_path, monkeypatch):
    install.change("rein", archive=archive(tmp_path))
    monkeypatch.setattr(install, "REIN_VERSION", "0.1.0")
    path = archive(tmp_path)
    data = path.read_bytes()
    monkeypatch.setattr(install, "REIN_SHA256", {path.name: hashlib.sha256(data).hexdigest()})

    @contextmanager
    def download(method, url, **kwargs):
        if url == scrcpy.URL:
            with fake_download(method, url, **kwargs) as response:
                yield response
            return
        assert url == f"https://github.com/naru-jpn/rein/releases/download/v0.1.0/{path.name}"
        yield httpx.Response(200, request=httpx.Request(method, url), content=data)

    monkeypatch.setattr(httpx, "stream", download)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    prompts = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "y")
    assert main(["setup", "--device"]) == 0
    assert len(prompts) == 1 and "Set up rein" in prompts[0]
    assert installed("rein")["version"] == "0.1.0"


def test_weigh_pypi_wheel_requires_hash_and_official_host(monkeypatch):
    url = "https://files.pythonhosted.org/packages/ab/cd/weigh-0.1.0-py3-none-any.whl"
    pinned = url + "#sha256=" + "a" * 64
    monkeypatch.setattr(install, "WEIGH_WHEEL", pinned)
    assert install.weigh_requirement() == "weigh @ " + pinned
    for invalid in (url, pinned[:-1], pinned.replace("files.pythonhosted.org", "example.org")):
        monkeypatch.setattr(install, "WEIGH_WHEEL", invalid)
        with pytest.raises(ValueError):
            install.weigh_requirement()


def test_forward_rein_global_flags(tmp_path, monkeypatch):
    install.change("rein", archive=archive(tmp_path))
    args = ["-d", "phone", "elements", "--json"]
    calls = []
    monkeypatch.setattr("subprocess.call", lambda command: calls.append(command) or 7)
    assert main(["rein", *args]) == 7
    assert calls == [[executable("rein", installed("rein")), *args]]


def test_device_diagnosis_uses_selected_agent(tmp_path, monkeypatch, capsys):
    from subprocess import CompletedProcess

    from autocruise.cli.commands import doctor
    from autocruise.core.models import DeviceInfo

    install.change("rein", archive=archive(tmp_path))
    devices = [
        DeviceInfo(serial="sim", platform="ios", kind="simulator"),
        DeviceInfo(serial="phone", platform="ios", kind="device"),
    ]
    monkeypatch.setattr(runtime, "ensure", lambda *args: None)
    monkeypatch.setattr(doctor, "is_managed", lambda *args: True)
    monkeypatch.setattr(ReinClient, "list_devices", lambda self: devices)
    monkeypatch.setattr(ReinClient, "get_info", lambda *args: pytest.fail("started an agent"))
    checks = [
        {"status": "ok", "message": "simulator agent is available"},
        {
            "status": "warning",
            "message": "device agent is not configured",
            "hint": "rein setup ios --team <TEAM_ID>",
        },
    ]

    def diagnose(command, **kwargs):
        assert command[1:] in (["doctor", "--json"], ["doctor", "ios", "--json"])
        return CompletedProcess(command, 0, json.dumps({"platforms": [{"name": "iOS", "checks": checks}]}))

    monkeypatch.setattr("subprocess.run", diagnose)
    assert main(["doctor", "--devices"]) == 1
    assert "--serial" in capsys.readouterr().out
    assert main(["doctor", "--serial", "sim", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert any(c.get("warning") and "device agent" in c["message"] for c in result["checks"])
    assert main(["doctor", "--devices", "--serial", "phone"]) == 1
    assert "autocruise rein setup ios --team" in capsys.readouterr().out
    devices.clear()
    assert main(["doctor", "--devices"]) == 1
    assert "No devices connected" in capsys.readouterr().out
