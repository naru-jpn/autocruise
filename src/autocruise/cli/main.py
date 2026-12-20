"""Public command grammar and error boundary."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import version

import httpx
from pydantic import ValidationError

from autocruise.cli.commands import doctor, explore, export, project, replay, scenarios, studio, tools
from autocruise.core.models import Category, Failure
from autocruise.devices.rein import ReinError
from autocruise.execution.failures import device_error, provider_error
from autocruise.project.config import AutocruiseConfig

HELP = """Mobile automation and testing, with AI when needed.

Getting started:
  demo        Try Library locally without a device
  setup       Install optional device or local AI tools
  uninstall   Remove managed tools, preserving projects
  rein        Run the managed rein CLI
  doctor      Check the project, devices and AI providers
  init        Create a new project
  studio      Open autocruise Studio

Execution:
  run         Run scenarios or test suites
  explore     Explore an app using a natural language goal
  replay      Replay recorded traces

Authoring:
  compile     Turn recorded traces into a scenario
  lint        Check scenarios for fragile locators
  schema      Print a JSON Schema

Analysis:
  report      Generate diagnostic reports
  export      Export recorded data"""

EXAMPLES = """Examples:
  autocruise init
  autocruise run scenarios/login.yaml
  autocruise explore "Open settings"
  autocruise studio"""


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(allow_abbrev=False, **kwargs)


def _build_parser(cfg: AutocruiseConfig | None = None) -> argparse.ArgumentParser:
    parser = Parser(
        prog="autocruise",
        usage="%(prog)s <command> [options]",
        description=HELP,
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {version('autocruise')}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>", help=argparse.SUPPRESS)
    defaults = cfg or AutocruiseConfig()
    for module in (doctor, project, studio, replay, explore, scenarios, export, tools):
        module.register(sub, cfg if module is replay else defaults)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    # Resolve profiles only after parsing. Help and version work even with malformed project files.
    # rein owns its entire argument grammar, including leading flags and --help.
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["rein"]:
        args = parser.parse_args(["rein"])
        args.arguments = argv[1:]
    else:
        args = parser.parse_args(argv)

    def error(failure: Failure):
        print(f"Error: {failure.message}", file=sys.stderr)
        if getattr(args, "json", False):
            print(
                json.dumps(
                    {
                        "status": "failed",
                        "succeeded": False,
                        "accepted": False,
                        "failure": failure.model_dump(mode="json"),
                        "results": [],
                    },
                    ensure_ascii=False,
                )
            )
        return 1

    try:
        if args.command in ("run", "replay", "explore", "studio"):
            from autocruise.tools.runtime import lifecycle

            with lifecycle():
                return args.handler(args)
        return args.handler(args)
    except ValidationError as exc:
        message = str(exc.errors(include_input=False, include_url=False)[0]["msg"])
        location = ".".join(map(str, exc.errors()[0]["loc"]))
        return error(
            Failure(
                category=Category.CONFIGURATION,
                code="invalid_input",
                message=f"{location or 'input'}: {message}",
            )
        )
    except ReinError as exc:
        return error(device_error(exc).describe())
    except httpx.HTTPError as exc:
        return error(provider_error(exc).describe())
    except (ValueError, OSError, RuntimeError, ImportError) as exc:
        return error(Failure(category=Category.CONFIGURATION, code="configuration_error", message=str(exc)))
    except Exception as exc:
        # SDK classes are available only when the optional provider was loaded.
        sdk = sys.modules.get("openai")
        if not isinstance(exc, getattr(sdk, "OpenAIError", ())):
            raise
        return error(provider_error(exc).describe())
