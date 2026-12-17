"""Install tools only on an explicit CLI request."""

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from autocruise.tools import MODELS, executable, installed, root, scrcpy
from autocruise.tools.install import REIN_REV, REIN_SHA256, WEIGH_REV, archive_name, change


def register(sub, cfg):
    for command, description in (
        ("setup", "Install or update managed tools."),
        ("uninstall", "Remove managed tools and preserve projects and shared caches."),
    ):
        p = sub.add_parser(command, description=description)
        p.add_argument("--device", action="store_true", help="Device automation and Android live video")
        p.add_argument("--ai", action="store_true", help="Local AI (weigh)")
        p.add_argument(
            "-y", "--yes", action="store_true", help="Confirm the selected changes without prompting"
        )
        if command == "setup":
            p.add_argument(
                "--rein-archive", type=Path, help="Trusted host archive with adjacent checksums.txt"
            )
            p.add_argument("--model", choices=MODELS, help="Local preset to prepare")
            p.add_argument("--update", action="store_true", help="Reinstall the compatible pinned versions")
        p.set_defaults(handler=execute, rein_archive=None, model=None, update=False)
    p = sub.add_parser("rein", description="Run the managed rein CLI, e.g. autocruise rein setup ios.")
    p.add_argument("arguments", nargs=argparse.REMAINDER)
    p.set_defaults(handler=forward)


def forward(args):
    from contextlib import ExitStack

    from autocruise.tools import lock

    with ExitStack() as stack:
        with lock("rein", "gate"):
            stack.enter_context(lock("rein", "users", shared=True))
        info = installed("rein")
        if not info:
            raise ValueError("Run autocruise setup --device first.")
        return subprocess.call([executable("rein", info), *args.arguments])


def confirm(question, default=False):
    answer = input(question + (" [Y/n] " if default else " [y/N] ")).strip().lower()
    return default if not answer else answer in ("y", "yes")


def execute(args):
    remove = args.command == "uninstall"
    device = bool(args.device or args.rein_archive)
    ai = bool(args.ai or args.model)
    print(f"{platform.system()} · {platform.machine()} · {root()}")
    if not (device or ai):
        if remove:
            device, ai = bool(installed("rein")), bool(installed("weigh"))
        elif args.yes or not sys.stdin.isatty():
            raise ValueError("Select --device and/or --ai for non-interactive setup.")
        else:
            device = confirm("Device automation (rein)?", True)
            if sys.platform == "darwin" and platform.machine() == "arm64":
                ai = confirm("Local AI (weigh)?")
    if not (device or ai):
        print("No changes.")
        return 0
    model = None
    if ai:
        model = args.model or (installed("weigh") or {}).get("model", MODELS[0])
    if remove:
        print("Projects, shared model caches and external installations will be preserved.")
    else:
        if device:
            print(f"rein · {REIN_REV[:8]} · ADB: {shutil.which('adb') or 'not on PATH'}")
            print(f"Android live video · {scrcpy.NAME} · verify or download from GitHub")
            if sys.platform == "darwin":
                developer = os.getenv("DEVELOPER_DIR")
                if not developer and shutil.which("xcode-select"):
                    developer = subprocess.run(
                        ["xcode-select", "-p"], check=False, capture_output=True, text=True
                    ).stdout.strip()
                print(f"Developer tools: {developer or 'Select Xcode for iOS'}")
            if (
                not args.rein_archive
                and not REIN_SHA256
                and not args.yes
                and sys.stdin.isatty()
                and (args.update or not installed("rein"))
            ):
                print("Signed downloads are pending. Use a trusted local build with checksums.txt.")
                path = input(f"Path to {archive_name()}: ").strip()
                if not path:
                    print("No changes.")
                    return 0
                args.rein_archive = Path(path).expanduser()
            if args.rein_archive:
                print(f"Install and execute trusted archive: {args.rein_archive}")
        if ai:
            if not args.model and not args.yes and sys.stdin.isatty():
                other = next(m for m in MODELS if m != model)
                if confirm(f"Use {other} instead of {model}?"):
                    model = other
            print(
                f"weigh · {WEIGH_REV[:8]} · {model} · Python 3.12 and model weights (may download several GB)"
            )
            print(f"Free space on home volume: {shutil.disk_usage(Path.home()).free / 1024**3:.1f} GiB")
    selected = [name for name, enabled in (("rein", device), ("weigh", ai)) if enabled]
    sys.stdout.flush()
    if not args.yes:
        if not sys.stdin.isatty():
            raise ValueError("Use --yes to confirm in non-interactive mode.")
        if not confirm(("Remove " if remove else "Set up ") + " and ".join(selected) + "?"):
            print("No changes.")
            return 0
    for tool in selected:
        status = change(
            tool,
            remove=remove,
            archive=args.rein_archive if tool == "rein" else None,
            model=model if tool == "weigh" else None,
            update=args.update,
        )
        print(f"{tool}: {status}")
    if not remove and device:
        print(f"{scrcpy.NAME}: SHA-256 verified. Restart any open Studio to use it.")
        print("Android: run adb start-server, then autocruise rein doctor android.")
        if sys.platform == "darwin":
            print("iPhone: pair in Xcode, enable Developer Mode and unlock the device.")
            print("  Select your device in Studio and choose Set up device, or use the CLI.")
            print("  Replace ABCDE12345 with your 10-character Apple development team ID.")
            print("  autocruise rein setup ios --team ABCDE12345")
            print("Simulator only: autocruise rein setup ios")
            print("Check the agent for your target: autocruise rein doctor ios")
    return 0
