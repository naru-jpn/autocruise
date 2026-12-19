# Contributing to autocruise

For a bug report, include the smallest scenario that reproduces the issue,
the command or Studio actions you used, and the expected and observed
results. Include the platform and versions when they matter. Replace
private app data with synthetic examples before sharing.

## Set up a checkout

Use Python 3.12+ and [uv](https://docs.astral.sh/uv/). Clone the repository
and install the development dependencies.

```sh
git clone https://github.com/naru-jpn/autocruise.git
cd autocruise
uv sync --locked --extra dev
uv run --no-sync ruff check src tests
uv run --no-sync pytest -q
```

The Python tests use fixtures and fakes. They need no phone or provider
credentials. For an interactive check, run `uv run --no-sync autocruise demo`
and follow the [Library quickstart](docs/quickstart.md).

## Choose the right layer

- Keep execution and verification behavior consistent across the CLI and
  Studio. Add a regression test at the layer that owns the behavior.
  See the [architecture and source map](docs/architecture.md).
- Keep server dependencies in the Studio extra so the CLI stays lightweight.
- Edit the frontend in `studio/src/`. Follow the [frontend guide](studio/README.md)
  to test and rebuild the bundled UI with Node.js 22.12+ and npm.
- Update the relevant [guide](docs/README.md) and examples when commands,
  scenario syntax, or defaults change.

## Check a real device

Use a separate project outside the checkout and a device you can safely
operate. Follow [device setup](docs/README.md#device-setup). Check the
selected serial and review the actions before running them. Keep private
scenarios, credentials, device identifiers and [run evidence](docs/evidence-and-logs.md)
out of commits and issue attachments.

## Submit a change

Describe the user-visible effect, how to reproduce it, and which checks
you ran. For device-specific changes, mention the OS and any untested
platforms. For packaging changes, build and inspect the distributions.

```sh
uv build
python3 .github/scripts/check_dist.py
```

## Publishing

Maintainers run **Publish** on `main` after CI passes. Enter the exact
version from `pyproject.toml` and the reviewed 40-character commit SHA.
The workflow checks the package, publishes via the `pypi` environment
using PyPI Trusted Publishing, then attaches the same files to the
GitHub release. No token is stored in this repository. If only the
GitHub step fails, rerun failed jobs to avoid uploading to PyPI twice.
