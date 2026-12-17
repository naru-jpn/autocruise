"""Start selected tools only at their local defaults, on the first real client."""

import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import httpx

from . import URLS, busy, executable, installed, lock, root


class ServiceError(RuntimeError):
    pass


def ready(tool, url, token=None, model=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    path = "/devices" if tool == "rein" else "/v1/models"
    try:
        response = httpx.get(url + path, headers=headers, timeout=5, trust_env=False)
        response.raise_for_status()
        data = response.json()
        if (
            tool == "rein"
            and isinstance(data, dict)
            and "value" in data
            and (
                data["value"] is None
                or (
                    isinstance(data["value"], list)
                    and all(
                        isinstance(item, dict)
                        and item.get("serial")
                        and item.get("platform") in ("ios", "android")
                        for item in data["value"]
                    )
                )
            )
        ):
            return True
        if tool == "weigh" and any(m["id"] == model for m in data["data"]):
            return True
    except httpx.ConnectError:
        return False
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise ServiceError(f"Cannot verify {tool} at {url}. Check the listener and credentials.") from exc
    raise ServiceError(f"Incompatible service or model at {url}. Check autocruise doctor.")


def launch(tool, data, model, token):
    binary = executable(tool, data)
    if not binary.is_file():
        raise ServiceError(f"Missing {tool}. Run autocruise setup again.")
    command = [str(binary), "serve"]
    env = dict(os.environ, HF_HUB_OFFLINE="1", PYTHONNOUSERSITE="1")
    env.pop("PYTHONPATH", None)
    key = "WEIGH_API_KEY" if tool == "weigh" else "REIN_SERVE_TOKEN"
    if token:
        env[key] = token
    elif env.get(key):
        raise ServiceError(f"Configure the client to use {key} before starting {tool}.")
    if tool == "weigh":
        if model != data["model"]:
            raise ServiceError(
                f"Managed weigh uses {data['model']}. Check --weigh-model or autocruise setup --ai."
            )
        command += ["--model", model, "--host", "127.0.0.1", "--port", "8000"]
    else:
        command += ["-addr", "127.0.0.1:7200"]
    supervisor = Path(__file__).with_name("supervisor.py")
    grace = "2" if tool == "rein" else "30"
    log_path = binary.parent.parent / "server.log"
    log_path.unlink(missing_ok=True)
    with log_path.open("xb") as log:
        os.fchmod(log.fileno(), 0o600)
        process = subprocess.Popen(
            [sys.executable, "-I", str(supervisor), tool, grace, *command],
            env=env,
            cwd=root(),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
    threading.Thread(target=process.wait, daemon=True).start()
    return process


class Runtime:
    def __init__(self):
        self.stack = ExitStack()
        self.locks = {tool: threading.Lock() for tool in URLS}
        self.held = {}

    def ensure(self, tool, token, model):
        with self.locks[tool]:
            if self.held.get(tool) == (token, model) and busy(tool, "running"):
                return
            if not installed(tool):
                return
            with lock(tool, "gate"), ExitStack() as lease:
                data = installed(tool)
                if not data:
                    return
                lease.enter_context(lock(tool, "users", shared=True))
                url = URLS[tool]
                if not ready(tool, url, token, model):
                    process = None
                    if not busy(tool, "running"):
                        process = launch(tool, data, model, token)
                    deadline = time.monotonic() + (90 if tool == "weigh" else 15)
                    while True:
                        if (process and process.poll() is not None) or time.monotonic() > deadline:
                            raise ServiceError(
                                f"Could not start {tool}. See {executable(tool, data).parent.parent / 'server.log'}"
                            )
                        time.sleep(0.15)
                        if ready(tool, url, token, model):
                            break
                if busy(tool, "running"):
                    if tool not in self.held:
                        self.stack.enter_context(lease.pop_all())
                    self.held[tool] = (token, model)


# Studio worker threads share the same invocation. The supervisor observes kernel
# locks, so even an abrupt client exit releases its claim on the server.
_active = None


@contextmanager
def lifecycle():
    global _active
    previous = _active
    runtime = Runtime()
    _active = runtime
    try:
        with runtime.stack:
            yield
    finally:
        _active = previous


def ensure(tool, url, token=None, model=None):
    if _active and url.rstrip("/") == URLS[tool] and os.environ.get("AUTOCRUISE_AUTOSTART") != "0":
        _active.ensure(tool, token, model)


def is_managed(tool, url):
    return bool(_active and url.rstrip("/") == URLS[tool] and tool in _active.held)
