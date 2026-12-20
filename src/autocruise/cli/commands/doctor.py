"""Diagnose a project without observing a device or invoking models by default."""

import json
import os
import shutil
import subprocess
from contextlib import ExitStack
from importlib.util import find_spec
from pathlib import Path

import httpx

from autocruise.ai.config import ROLES, Provider
from autocruise.ai.privacy import is_remote
from autocruise.ai.providers.vision import create_system2
from autocruise.ai.providers.weigh import WeighClient
from autocruise.ai.registry import Registry, credentials
from autocruise.cli import targets
from autocruise.core.models import Element, Observation
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.execution.failures import StopExecution
from autocruise.project.config import load_config
from autocruise.tools import URLS, busy, executable, installed
from autocruise.tools.runtime import ServiceError, ensure, is_managed, lifecycle
from autocruise.tools.scrcpy import NAME, managed_server


def register(sub, cfg):
    p = sub.add_parser("doctor", description="Check the project, device and provider configuration.")
    p.add_argument(
        "--test-ai", action="store_true", help="Run one synthetic request per provider. May incur charges."
    )
    p.add_argument(
        "--devices",
        action="store_true",
        help="List devices and check host prerequisites without starting device agents.",
    )
    p.add_argument("--serial", help="Check a specific device (implies --devices).")
    p.add_argument("--profile")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=execute)


def probe(registry, name, provider):
    bound = registry.bind("diagnostic", name, provider)
    sample = Observation(step=1, elements=[Element(index=0, role="button", text="Example")])
    if provider.type == "weigh":
        bound.predict("Find Example", sample, [])
    else:
        bound.decide("Find Example", sample, [])


def check_devices(project, serial, add):
    """Only query the server's inventory and rein's read-only host diagnosis."""
    with (
        lifecycle(),
        ReinClient(base_url=project.rein_url, token=os.getenv("REIN_SERVE_TOKEN"), timeout=15) as client,
    ):
        devices = client.list_devices()
        managed = is_managed("rein", project.rein_url)
        for device in devices:
            state = device.state if device.state != device.kind else ""
            label = " · ".join(filter(None, (device.platform, device.kind, device.model, state)))
            add(device.serial, True, label, warning=not device.connected)
        try:
            selected = ReinClient.select_device(devices, serial)
        except ReinError as exc:
            add(
                "Device",
                False,
                "Multiple devices connected. Use autocruise doctor --serial <serial> and autocruise run --serial <serial>."
                if exc.code == "ambiguous_device"
                else exc.message + ". Check USB pairing and the serial number.",
            )
            selected = None
        if selected:
            ready = selected.connected
            add(
                "Device",
                ready,
                f"Selected {selected.serial}"
                if ready
                else f"{selected.state}. Unlock and authorize the device.",
            )
        if not managed:
            add(
                "Host",
                True,
                "External rein server. Run rein doctor on its host to check agents.",
                warning=True,
            )
            return
        check_host(selected, add)


def check_host(selected, add):
    info = installed("rein")
    target = selected.platform if selected and selected.platform in ("android", "ios") else None
    if target in (None, "android"):
        adb = shutil.which("adb")
        add(
            "ADB CLI",
            True,
            adb or "Not on PATH. Add Android SDK platform-tools to PATH to run adb start-server.",
            warning=not adb,
        )
    try:
        # A nonzero exit also carries useful JSON when no platform is ready.
        result = subprocess.run(
            [executable("rein", info), "doctor", *([target] if target else []), "--json"],
            check=False,
            capture_output=True,
            timeout=25,
        )
        platforms = json.loads(result.stdout)["platforms"]
        if not isinstance(platforms, list) or not platforms:
            raise ValueError
        for platform in platforms:
            if not platform["checks"]:
                raise ValueError
            for item in platform["checks"]:
                msg = item["message"]
                hint = item.get("hint", "")
                if hint.startswith("rein "):
                    hint = "autocruise " + hint
                # rein reports both iOS agent kinds even if only one is installed.
                required = selected and msg.startswith(f"{selected.kind} agent is not configured")
                error = item["status"] == "error" or bool(required)
                add(
                    platform["name"],
                    not error,
                    f"{msg} · {hint}" if hint else msg,
                    warning=not error and item["status"] == "warning",
                )
    except (subprocess.TimeoutExpired, OSError, ValueError, TypeError, KeyError, AttributeError):
        add("Host", False, "Could not read host checks. Run autocruise rein doctor for details.")


def execute(args):
    project = load_config(profile=args.profile)
    ai = project.ai
    checks = []

    def add(name, ok, message, *, warning=False):
        check = {"name": name, "ok": ok, "message": message}
        if warning:
            check["warning"] = True
        checks.append(check)

    try:
        files = Path(project.scenarios_dir)
        count = (
            len(targets.scenarios([files], project.profile))
            if any(files.rglob("*.yaml")) or any(files.rglob("*.yml")) or any(files.rglob("*.json"))
            else 0
        )
        add("Project", True, f"{project.project_name}, {count} scenarios")
    except (ValueError, OSError):
        add("Project", False, "Invalid scenario. Run autocruise lint for details.")
    standby = {}
    if project.demo:
        add("Device", find_spec("PIL") is not None, "Library demo (local)")
    else:
        for tool, url in (("rein", project.rein_url), ("weigh", project.weigh_url)):
            if url.rstrip("/") != URLS[tool] or os.getenv("AUTOCRUISE_AUTOSTART") == "0":
                add(tool, True, "External endpoint configured")
                continue
            try:
                info = installed(tool)
                if info:
                    state = "running" if busy(tool, "running") else "on demand"
                    ok = executable(tool, info).is_file()
                    if ok and state == "on demand":
                        standby[tool] = info
                    detail = info.get("model") or info.get("version")
                    if tool == "rein":
                        detail += (
                            f" · {NAME} verified"
                            if managed_server()
                            else " · For Android live video, run autocruise setup --device"
                        )
                    add(
                        tool,
                        ok,
                        f"Managed · {info['revision'][:8]} · {detail} · {state}"
                        if ok
                        else "Missing executable. Repeat setup.",
                    )
            except (ValueError, OSError, KeyError) as exc:
                add(tool, False, str(exc))
        try:
            if args.devices or args.serial:
                check_devices(project, args.serial or project.serial, add)
            else:
                with ReinClient(
                    base_url=project.rein_url, token=os.getenv("REIN_SERVE_TOKEN"), timeout=2
                ) as client:
                    devices = client.list_devices()
                    ok = any(not project.serial or item.serial == project.serial for item in devices)
                    managed = (
                        project.rein_url.rstrip("/") == URLS["rein"]
                        and installed("rein")
                        and busy("rein", "running")
                    )
                    source = "Managed" if managed else "External"
                    add(
                        "Device",
                        ok,
                        f"{source} · {len(devices)} devices found" if ok else "No matching device",
                    )
        except (ReinError, httpx.HTTPError, OSError, ValueError) as exc:
            if (
                not (args.devices or args.serial)
                and "rein" in standby
                and isinstance(exc.__cause__, httpx.ConnectError)
            ):
                add(
                    "Device",
                    True,
                    "Standby · devices not checked. Run autocruise doctor --devices.",
                    warning=True,
                )
            else:
                add(
                    "Device",
                    False,
                    "Cannot list devices. Run autocruise setup --device or check rein serve and REIN_SERVE_TOKEN.",
                )
    add(
        "Privacy",
        True,
        f"remote={ai.privacy.allow_remote}, remote screenshots={ai.privacy.allow_remote_screenshots}, input redaction={ai.privacy.redact_inputs}",
    )
    providers = dict(ai.providers)
    if not ai.enabled:
        add("AI", True, "Disabled by profile")
        providers = {}
    elif (not providers and args.test_ai and "exploration" not in ai.model_fields_set) or (
        project.recovery in ("local", "hybrid") and "recovery" not in ai.model_fields_set
    ):
        providers["_weigh"] = Provider(type="weigh", model=project.weigh_model, base_url=project.weigh_url)
    elif not providers:
        add("AI", True, "No named providers configured")

    with ExitStack() as stack:
        if args.test_ai and not project.demo:
            stack.enter_context(lifecycle())
        registry = Registry(ai, stack, WeighClient, create_system2)
        for name, provider in providers.items():
            roles = [r for r in ROLES if name in ai.names(r)]
            label = f"{name} ({provider.type}, {provider.model})"
            try:
                ai.privacy.authorize(provider.url, vision="verification" in roles)
                key = credentials(provider)
                if provider.type in ("openai", "gemini") and find_spec("openai") is None:
                    raise ValueError("Install autocruise[openai].")
                message = "Configured"
                if provider.type == "weigh" and not is_remote(provider.url):
                    if args.test_ai and not project.demo:
                        ensure("weigh", provider.url, key, provider.model)
                    headers = {"Authorization": f"Bearer {key}"} if key else {}
                    with httpx.Client(
                        base_url=provider.url, headers=headers, trust_env=False, timeout=2
                    ) as http:
                        models = http.get("/v1/models").raise_for_status().json()["data"]
                        if not any(m.get("id") == provider.model for m in models):
                            raise ValueError("Model unavailable on weigh server.")
                        message = "Model available"
                if args.test_ai:
                    probe(registry, name, provider)
                    message = "Synthetic inference completed"
                add(label, True, message)
            except httpx.ConnectError:
                if (
                    not project.demo
                    and not args.test_ai
                    and provider.type == "weigh"
                    and "weigh" in standby
                    and provider.url.rstrip("/") == URLS["weigh"]
                    and standby["weigh"]["model"] == provider.model
                ):
                    add(label, True, "Standby · model will load on demand")
                else:
                    add(label, False, "Provider unavailable or invalid response")
            except StopExecution as exc:
                add(label, False, exc.code)
            except (httpx.HTTPError, OSError, KeyError, TypeError, AttributeError):
                add(label, False, "Provider unavailable or invalid response")
            except (ImportError, ValueError, ServiceError) as exc:
                add(label, False, str(exc))
        result = {
            "ok": all(check["ok"] for check in checks),
            "checks": checks,
            "ai": registry.meter.usage.model_dump(),
        }
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        for check in checks:
            symbol = "!" if check.get("warning") else "✓" if check["ok"] else "✗"
            print(f"{symbol} {check['name']}  {check['message']}")
    return int(not result["ok"])
