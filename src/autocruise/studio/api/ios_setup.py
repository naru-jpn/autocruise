"""Prepare the managed iOS agent on this Mac. Never accept a command or project path."""

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from autocruise.tools import executable, installed, lock
from autocruise.tools.runtime import is_managed

from ..errors import Problem


class IOSSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    serial: str = Field(min_length=1, max_length=512)
    team: str | None = Field(default=None, pattern=r"^[A-Z0-9]{10}$")
    prefix: str | None = Field(default=None, max_length=150, pattern=r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*$")


class SigningOptions(BaseModel):
    teams: list[str]


def development_teams():
    """Use public certificate subjects only. Neither common names nor keys leave the Mac."""
    teams = set()
    try:
        certs = subprocess.check_output(
            ["/usr/bin/security", "find-certificate", "-a", "-c", "Apple Development:", "-p"],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        for cert in re.findall(rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", certs, re.DOTALL)[
            :32
        ]:
            result = subprocess.run(
                ["/usr/bin/openssl", "x509", "-noout", "-subject", "-nameopt", "multiline", "-checkend", "0"],
                input=cert,
                check=False,
                capture_output=True,
                timeout=2,
            )
            match = re.search(
                rb"^\s*organizationalUnitName\s*=\s*([A-Z0-9]{10})\s*$", result.stdout, re.MULTILINE
            )
            if not result.returncode and match:
                teams.add(match[1].decode("ascii"))
    except (OSError, subprocess.SubprocessError):
        pass  # Manual entry is always available.
    return sorted(teams)


def build(binary: Path, request: IOSSetup):
    args = [binary, "setup", "ios"]
    if request.team:
        args.extend(["--team", request.team])
    if request.prefix:
        args.extend(["--bundle-prefix", request.prefix])
    # Xcode output contains account names and local paths. Never forward or log it.
    with subprocess.Popen(
        args,
        cwd=binary.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            _, errors = process.communicate(timeout=600)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise Problem(
                502, "device_unavailable", "Setup timed out. Check Xcode for prompts and retry."
            ) from None
        if process.returncode:
            message = "Could not build the agent. Check Xcode and the installed iOS platform, then retry."
            if b"bundle identifier" in errors.lower():
                message = "Check the bundle ID prefix or use the default for your team."
            elif any(
                key in errors.lower() for key in (b"provision", b"signing", b"no account", b"certificate")
            ):
                message = "Check your account, team and signing certificate in Xcode, then retry."
            raise Problem(502, "device_unavailable", message)


def register(router, inspector):
    def require_managed():
        settings = inspector.settings
        if sys.platform != "darwin" or settings.demo or not is_managed("rein", settings.rein_url):
            raise Problem(403, "forbidden", "Setup requires managed rein on a Mac.")

    @router.get("/devices/ios/signing")
    def signing_options() -> SigningOptions:
        require_managed()
        return SigningOptions(teams=development_teams())

    @router.post("/devices/ios/setup", status_code=204)
    def setup_ios(request: IOSSetup):
        require_managed()
        kind = "device" if request.team else "simulator"
        if request.prefix and not request.team:
            raise Problem(422, "invalid_request", "A bundle prefix requires a team.")
        try:
            with lock("rein", "ios-setup", wait=False):
                if not any(
                    d.serial == request.serial and d.platform == "ios" and d.kind == kind
                    for d in inspector.devices()
                ):
                    raise Problem(409, "device_unavailable", "Reconnect the selected device and retry.")
                inspector.leases.epoch(request.serial)
                info = installed("rein")
                if not info:
                    raise Problem(409, "device_unavailable", "Run autocruise setup --device first.")
                build(executable("rein", info), request)
        except BlockingIOError as exc:
            raise Problem(
                409, "device_busy", "Another setup is in progress. Retry when it finishes."
            ) from exc
        except (OSError, ValueError) as exc:
            raise Problem(502, "device_unavailable", "Check managed rein with autocruise doctor.") from exc
