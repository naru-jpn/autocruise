"""Diagnose a project without observing a device or invoking models by default."""

import json
import os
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


def register(sub, cfg):
    p = sub.add_parser("doctor", description="Check the project, device and provider configuration.")
    p.add_argument(
        "--test-ai", action="store_true", help="Run one synthetic request per provider. May incur charges."
    )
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


def execute(args):
    project = load_config(profile=args.profile)
    ai = project.ai
    checks = []

    def add(name, ok, message):
        checks.append({"name": name, "ok": ok, "message": message})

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
    if project.demo:
        add("Device", find_spec("PIL") is not None, "Library demo (local)")
    else:
        try:
            with ReinClient(
                base_url=project.rein_url, token=os.getenv("REIN_SERVE_TOKEN"), timeout=2
            ) as client:
                devices = client.list_devices()
                ok = any(not project.serial or item.serial == project.serial for item in devices)
                add("Device", ok, f"{len(devices)} devices found" if ok else "No matching device")
        except (ReinError, httpx.HTTPError, OSError, ValueError):
            add("Device", False, "Cannot list devices. Check rein serve and REIN_SERVE_TOKEN.")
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
        registry = Registry(ai, stack, WeighClient, create_system2)
        for name, provider in providers.items():
            roles = [r for r in ROLES if name in ai.names(r)]
            label = f"{name} ({provider.type}, {provider.model})"
            try:
                ai.privacy.authorize(provider.url, vision="verification" in roles)
                credentials(provider)
                if provider.type in ("openai", "gemini") and find_spec("openai") is None:
                    raise ValueError("Install autocruise[openai].")
                message = "Configured"
                if provider.type == "weigh" and not is_remote(provider.url):
                    with httpx.Client(base_url=provider.url, trust_env=False, timeout=2) as http:
                        models = http.get("/v1/models").raise_for_status().json()["data"]
                        if not any(m.get("id") == provider.model for m in models):
                            raise ValueError("Model unavailable on weigh server.")
                        message = "Model available"
                if args.test_ai:
                    probe(registry, name, provider)
                    message = "Synthetic inference completed"
                add(label, True, message)
            except StopExecution as exc:
                add(label, False, exc.code)
            except (httpx.HTTPError, OSError, KeyError, TypeError, AttributeError):
                add(label, False, "Provider unavailable or invalid response")
            except (ImportError, ValueError) as exc:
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
            print(f"{'✓' if check['ok'] else '✗'} {check['name']}  {check['message']}")
    return int(not result["ok"])
