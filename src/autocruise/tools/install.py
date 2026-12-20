"""Stage a complete install, then atomically switch the active record."""

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from . import busy, executable, installed, lock, root, scrcpy

WEIGH_REV = "a2eb29314f9011b09ccb3355112a18f6104c7879"
WEIGH_VERSION = "0.1.0"
WEIGH_WHEEL = (
    "https://files.pythonhosted.org/packages/91/e8/5765e22a4a5a34ecdb792a11ad6ab6345d5e81b055571830b2193b583e45/"
    f"weigh-{WEIGH_VERSION}-py3-none-any.whl"
    "#sha256=2ca91fdfc39bc0c0203fcb23ab2303f2c6f802a6755b2f594d66024cc60d0705"
)
REIN_REV = "9ef90a8acba6d20332a72adcb2a8b9963d75979b"
REIN_VERSION = "0.1.0"
REIN_SHA256 = {
    "rein_0.1.0_darwin_amd64.tar.gz": "ce388f85c342260b3b19889cc53defd58c0b315c4a7d7346759c31100b23926c",
    "rein_0.1.0_darwin_arm64.tar.gz": "10194e13eece0670e36098e893e12f7833194a59fc3ae03d6b6268509fc83c37",
    "rein_0.1.0_linux_amd64.tar.gz": "8ee485768c7941f9889ab41a8dedb956099d605492a7d4459a7e3d931d6721f5",
    "rein_0.1.0_linux_arm64.tar.gz": "7c121e83bb604358ef526505076bd8ca33f4865963ca8da68dd7c6401239a21b",
}


def run(*args, cwd, capture=False):
    try:
        return subprocess.run(
            args, cwd=cwd, check=True, text=True, stdout=subprocess.PIPE if capture else sys.stderr
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(
            f"{Path(args[0]).name} failed (exit {exc.returncode}). Check the output above."
        ) from exc


def archive_name():
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine())
    if sys.platform not in ("darwin", "linux") or not arch:
        raise ValueError("Use an external rein server on this platform.")
    return f"rein_{REIN_VERSION}_{sys.platform}_{arch}.tar.gz"


def get_archive(source, tmp):
    name = archive_name()
    expected = REIN_SHA256.get(name)
    if not expected:
        raise ValueError(f"Missing release checksum for {name}")
    if source:
        archive = Path(source).expanduser().resolve()
        if archive.name != name:
            raise ValueError(f"Expected {name} for this host.")
    else:
        archive = tmp / name
        url = f"https://github.com/naru-jpn/rein/releases/download/v{REIN_VERSION}/{name}"
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with archive.open("wb") as dest:
                for chunk in response.iter_bytes():
                    dest.write(chunk)
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("rein archive checksum mismatch.")
    return data


def install_rein(folder, source):
    from io import BytesIO

    with TemporaryDirectory() as temp:
        payload = get_archive(source, Path(temp))
    (folder / "bin").mkdir()
    binary = folder / "bin/rein"
    with tarfile.open(fileobj=BytesIO(payload), mode="r:gz") as archive:
        if archive.getnames() != ["rein", "LICENSE", "THIRD_PARTY_NOTICES.md"]:
            raise ValueError("Unexpected rein archive contents.")
        for member in archive:
            if not member.isfile() or not 0 < member.size <= 128 * 1024**2:
                raise ValueError("Expected regular files in rein archive.")
            dest = binary if member.name == "rein" else folder / member.name
            dest.write_bytes(archive.extractfile(member).read())
    binary.chmod(0o755)
    info = json.loads(run(binary, "version", "--json", cwd=folder, capture=True))
    if (
        info.get("build") != "embedded"
        or info.get("version") != REIN_VERSION
        or info.get("commit") != REIN_REV
    ):
        raise ValueError(f"Expected embedded rein {REIN_VERSION} from {REIN_REV[:8]}.")
    return {"version": REIN_VERSION, "revision": REIN_REV}


def weigh_requirement():
    url, _, digest = WEIGH_WHEEL.partition("#sha256=")
    if not url.startswith("https://files.pythonhosted.org/packages/") or not url.endswith(".whl"):
        raise ValueError("Expected the published weigh wheel on PyPI.")
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Missing or invalid weigh wheel checksum.")
    return f"weigh @ {WEIGH_WHEEL}"


def install_weigh(folder, model):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("Local weigh requires Apple Silicon. Use an external provider on this host.")
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("Install uv to set up local AI.")
    run(uv, "venv", "--python", "3.12", folder, cwd=folder.parent)
    run(
        uv,
        "pip",
        "install",
        "--python",
        folder / "bin/python",
        weigh_requirement(),
        cwd=folder,
    )
    binary = folder / "bin/weigh"
    info = json.loads(run(binary, "models", "show", model, "--json", cwd=folder, capture=True))
    if info.get("source") != "built-in":
        raise ValueError("Expected a built-in weigh model.")
    run(binary, "models", "download", model, cwd=folder)
    return {"revision": WEIGH_REV, "model": model}


def change(tool, *, archive=None, model=None, remove=False, update=False):
    # Ask an idle supervisor to finish its grace period early. Active clients
    # always win. Never send a signal to a PID discovered outside this process.
    if (root() / f"{tool}.running").exists() and busy(tool, "running") and not busy(tool, "users"):
        stop = root() / f"{tool}.stop"
        stop.touch()
        try:
            for _ in range(70):
                if not busy(tool, "running") or busy(tool, "users"):
                    break
                time.sleep(0.1)
        finally:
            stop.unlink(missing_ok=True)
    with lock(tool, "gate"):
        old = installed(tool)
        record = root() / f"{tool}.json"
        if remove and not old:
            return "not installed"
        if not remove and old and not update and not archive and executable(tool, old).is_file():
            revision = WEIGH_REV if tool == "weigh" else REIN_REV
            if (
                old["revision"] == revision
                and old.get("model") == model
                and (tool != "rein" or old.get("version") == REIN_VERSION)
            ):
                if tool == "rein" and scrcpy.ensure_server(root() / old["dir"]):
                    return "installed Android live video support"
                return "already installed"
        if busy(tool, "users") or busy(tool, "running"):
            raise ValueError(f"{tool} is in use. Close active sessions and retry after idle shutdown.")
        if remove:
            record.unlink()
        else:
            folder = root() / f"{tool}-{uuid.uuid4().hex}"
            pending = folder.with_suffix(".json")
            try:
                if tool == "rein":
                    folder.mkdir(mode=0o700)
                    data = install_rein(folder, archive)
                    scrcpy.ensure_server(folder)
                else:
                    data = install_weigh(folder, model)
                (folder / ".managed").touch()
                pending.write_text(json.dumps(dict(data, dir=folder.name)))
                os.replace(pending, record)
            except tarfile.TarError as exc:
                raise ValueError("Invalid rein archive.") from exc
            finally:
                pending.unlink(missing_ok=True)
                if (installed(tool) or {}).get("dir") != folder.name:
                    shutil.rmtree(folder, ignore_errors=True)
        if old:
            shutil.rmtree(root() / old["dir"])
        return "removed" if remove else "installed"
