"""Optional, user-installed tools. Project files never select executables."""

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

MODELS = ("weigh-2b-base", "weigh-4b-base")
URLS = {"rein": "http://127.0.0.1:7200", "weigh": "http://127.0.0.1:8000"}


def root() -> Path:
    if override := os.getenv("AUTOCRUISE_TOOLS_HOME"):
        if not Path(override).is_absolute():
            raise ValueError("AUTOCRUISE_TOOLS_HOME must be absolute.")
        return Path(override).resolve()
    return Path.home() / ".autocruise" / "tools"


def installed(tool):
    path = root() / f"{tool}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or not re.fullmatch(tool + "-[a-f0-9]{32}", str(data.get("dir"))):
        raise ValueError(f"Invalid tool record: {path}")
    if not re.fullmatch("[a-f0-9]{40}", str(data.get("revision"))):
        raise ValueError(f"Invalid revision: {path}")
    folder = root() / data["dir"]
    if folder.is_symlink() or not (folder / ".managed").is_file() or (folder / ".managed").is_symlink():
        raise ValueError(f"Unrecognized installation: {folder}")
    if tool == "weigh" and data.get("model") not in MODELS:
        raise ValueError(f"Invalid local model in {path}")
    return data


def executable(tool, data):
    return root() / data["dir"] / "bin" / tool


def default_model():
    # A broken optional tool must not prevent linting or editing a project.
    try:
        data = installed("weigh")
    except (OSError, ValueError):
        return MODELS[0]
    return data["model"] if data else MODELS[0]


@contextmanager
def lock(tool, kind, *, shared=False, wait=True):
    if os.name != "posix":
        raise ValueError("Managed tools require macOS or Linux. Use an external server.")
    import fcntl

    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root() / f"{tool}.{kind}").open("a") as handle:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        fcntl.flock(handle, mode | (0 if wait else fcntl.LOCK_NB))
        yield


def busy(tool, kind):
    try:
        with lock(tool, kind, wait=False):
            return False
    except BlockingIOError:
        return True
