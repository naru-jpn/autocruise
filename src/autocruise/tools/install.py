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

WEIGH_REV = "169938ec10028b7bdb04a26ad68069854f31f38d"
# Only set this after the release wheel has been verified against PyPI.
WEIGH_WHEEL: str | None = None
REIN_REV = "c47db83e6615f8c989cca9e198f865c228f89f0e"
# Populate these from verified, signed release artifacts before enabling remote installs.
REIN_VERSION = "dev"
REIN_SHA256: dict[str, str] = {}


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
    if source:
        archive = Path(source).expanduser().resolve()
        if archive.name != name:
            raise ValueError(f"Expected {name} for this host.")
        lines = (archive.parent / "checksums.txt").read_text().splitlines()
        matches = [line.split()[0] for line in lines if len(line.split()) == 2 and line.split()[1] == name]
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous checksum for {name}")
        if REIN_VERSION != "dev" and name not in REIN_SHA256:
            raise ValueError(f"Missing release checksum for {name}")
        expected = REIN_SHA256.get(name, matches[0])
    else:
        if REIN_VERSION == "dev" or name not in REIN_SHA256:
            raise ValueError(
                f"No signed rein release configured. Use --rein-archive /path/to/{name} "
                "with checksums.txt from a trusted build, or start rein serve."
            )
        archive = tmp / name
        expected = REIN_SHA256[name]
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
    if WEIGH_WHEEL is None:
        return f"weigh @ git+https://github.com/naru-jpn/weigh.git@{WEIGH_REV}"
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
