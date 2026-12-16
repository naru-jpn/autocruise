"""Options shared by execution commands."""

import argparse
import os
from pathlib import Path

from autocruise.execution.runner import Connection
from autocruise.project.config import AutocruiseConfig


def connection(args: argparse.Namespace) -> Connection:
    return Connection(
        serial=args.serial,
        app=args.app,
        rein_url=args.rein_url,
        rein_token=args.rein_token,
        weigh_url=args.weigh_url,
        weigh_model=args.weigh_model,
        s2_provider=args.provider,
        s2_model=args.model,
        s2_base_url=args.base_url,
        audio_source=args.audio_source,
        audio_save_clips=args.audio_save_clips,
    )


def execution_options(parser, cfg: AutocruiseConfig | None = None):
    device = parser.add_argument_group("Device and project")
    device.add_argument("--profile", help="Profile in autocruise.toml")
    device.add_argument("--serial", help="Device serial")
    device.add_argument("--app", help="App bundle or package ID")
    device.add_argument("--rein-url", help="rein server URL")
    device.add_argument(
        "--rein-token", default=os.getenv("REIN_SERVE_TOKEN"), help="Defaults to REIN_SERVE_TOKEN"
    )
    ai = parser.add_argument_group("AI providers")
    ai.add_argument("--weigh-url", help="Local weigh server URL")
    ai.add_argument("--weigh-model", default=cfg.weigh_model if cfg else None, help="Local model name")
    ai.add_argument(
        "--provider",
        choices=("openai", "gemini", "anthropic", "openai-compatible"),
        help="Override the action, vision or triage provider.",
    )
    ai.add_argument("--model", help="Remote model name")
    ai.add_argument("--base-url", help="Base URL for openai-compatible")
    output = parser.add_argument_group("Output")
    modes = output.add_mutually_exclusive_group()
    modes.add_argument("--verbose", action="store_true", help="Show individual steps")
    modes.add_argument("--quiet", action="store_true", help="Only show failures")
    modes.add_argument("--json", action="store_true", help="Write a single JSON summary to stdout")
    output.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    output.add_argument("--report", type=Path, help="Save a JSON summary")
    output.add_argument("--junit", type=Path, help="Save JUnit XML")
    output.add_argument("--trace-dir", type=Path, help="Parent directory for run evidence")
    audio = parser.add_argument_group("Audio")
    audio.add_argument("--audio-source", help="Capture source, e.g. ios or file:clip.wav")
    audio.add_argument("--audio-save-clips", choices=("on_fail", "always", "never"), help="Audio clip policy")
    advanced = parser.add_argument_group("Advanced")
    advanced.add_argument("--theta-done", type=float, default=0.85, help="Completion confidence threshold")
    advanced.add_argument("--theta-action", type=float, default=0.80, help="Action confidence threshold")
    return advanced
