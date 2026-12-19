from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from autocruise.project.config import AutocruiseConfig, load_config
from autocruise.project.workspace import (
    register_project,
    resolve_project_paths,
)
from autocruise.tools.scrcpy import managed_server


def register(sub, cfg: AutocruiseConfig) -> None:
    demo = sub.add_parser("demo", description="Open the local Library demo without a phone or rein.")
    demo.add_argument(
        "--dir",
        type=Path,
        default=Path.home() / ".autocruise" / "library",
        help="New folder or existing demo",
    )
    demo.add_argument("--init-only", action="store_true", help="Create the demo without starting Studio")
    demo.add_argument("--port", type=int, default=7300)
    demo.set_defaults(
        handler=_cmd_ui,
        host="127.0.0.1",
        scenarios_dir=None,
        runs_dir=None,
        rein_url=None,
        rein_token=None,
        weigh_url=None,
        weigh_dir=None,
        device_playback=False,
        scrcpy_server=None,
    )
    # `autocruise studio`
    p_ui = sub.add_parser(
        "studio",
        description="Launch the local autocruise Studio web UI (127.0.0.1)",
    )
    p_ui.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_ui.add_argument("--port", type=int, default=7300, help="Bind port (default: 7300)")
    p_ui.add_argument("--scenarios-dir", type=Path, default=None)
    p_ui.add_argument("--runs-dir", type=Path, default=None)
    p_ui.add_argument(
        "--rein-url",
        default=None,
    )
    p_ui.add_argument(
        "--rein-token",
        default=os.environ.get("REIN_SERVE_TOKEN"),
    )
    p_ui.add_argument(
        "--weigh-url",
        default=None,
    )
    p_ui.add_argument(
        "--weigh-dir",
        type=Path,
        default=None,
        help="Optional path to local `weigh` repo for Flywheel model listing & training",
    )

    p_ui.add_argument(
        "--device-playback",
        action="store_true",
        help="Use native USB playback for audio checks without a configured source",
    )
    p_ui.add_argument(
        "--scrcpy-server", type=Path, help="Override the managed scrcpy-server-v4.0 for Android capture"
    )
    p_ui.set_defaults(handler=_cmd_ui)


def _cmd_ui(args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from autocruise.studio import StudioSettings, create_app
    except ImportError:
        print(
            "Studio could not load. Check the installation. See https://github.com/naru-jpn/autocruise#installation",
            file=sys.stderr,
        )
        return 1

    root = Path.cwd()
    if args.command == "demo":
        from autocruise.demo import open_demo

        root = open_demo(args.dir)
        print(f"Library demo at {root}. To replay in the terminal, run 'autocruise run' there.", flush=True)
        if args.init_only:
            return 0
    cfg = load_config(root / "autocruise.toml")
    paths = resolve_project_paths(root, cfg)
    weigh_dir = args.weigh_dir or (Path(cfg.weigh_dir) if cfg.weigh_dir else None)
    if weigh_dir is None:
        sibling = Path.cwd().parent / "weigh"
        if (sibling / "src/weigh").is_dir():
            weigh_dir = sibling

    settings = StudioSettings(
        workspace_dir=paths.root,
        device_playback=args.device_playback,
        scrcpy_server=args.scrcpy_server or (None if cfg.demo else managed_server()),
        scenarios_dir=args.scenarios_dir or paths.scenarios_dir,
        runs_dir=args.runs_dir or paths.runs_dir,
        models_dir=paths.models_dir,
        baselines_dir=paths.baselines_dir,
        project_name=cfg.project_name or paths.root.name,
        rein_url=args.rein_url or cfg.rein_url,
        rein_token=args.rein_token,
        weigh_url=args.weigh_url or cfg.weigh_url,
        weigh_dir=weigh_dir,
        weigh_model=cfg.weigh_model,
        deny_words=list(cfg.deny_words),
    )
    if cfg.demo:
        settings.demo = True
        settings.rein_url = "demo://library"
        settings.rein_token = None
    else:
        register_project(paths.root, name=settings.project_name)
    app = create_app(settings)
    print(f"Open http://{args.host}:{args.port}/ in your browser.", flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0
