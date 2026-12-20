# autocruise documentation

[Try Library](quickstart.md) to save a book, inspect the screen before
and after each action, and replay the same YAML from the command line.
The simulated app runs locally without a phone or an AI provider.

## Installation

[Install the CLI and Studio](../README.md#installation) to follow these guides.
You can [uninstall autocruise](../README.md#uninstall) without removing your projects.

For a [source checkout](../CONTRIBUTING.md#set-up-a-checkout), choose the
dependencies you need from the repository root.

| Command | Includes |
| --- | --- |
| `uv sync --locked` | CLI, device replay, Library and the prebuilt Studio UI |
| `uv sync --locked --extra openai` | All standard features and the OpenAI SDK |
| `uv sync --locked --extra all` | CLI, Studio and the OpenAI SDK |

If you use a checkout on macOS or Linux, run `source .venv/bin/activate`
in each terminal before changing to your project directory.

## Device setup

1. [Set up device automation](tools.md#device-automation) or run your own
   [rein](https://github.com/naru-jpn/rein#installation) server.
2. Prepare [Android](tools.md#android), [a physical iPhone](tools.md#physical-iphone)
   or [iOS Simulator](tools.md#ios-simulator). Unlock your device. Use `autocruise rein devices` for a managed install
   or `rein devices` for a standalone install.
3. [Create a project for your app](quickstart.md#connect-your-own-app).
   Run [`autocruise doctor --devices`](tools.md#check-device-readiness) to check device readiness and **Find devices** in Studio to connect.
4. For AI exploration, [configure a provider](ai-providers.md) separately.
   Local inference uses [weigh](https://github.com/naru-jpn/weigh) on Apple Silicon.

## Choose a workflow

| I want to… | Start here |
| --- | --- |
| Turn device interactions into steps | [Record a scenario](studio.md#record-a-scenario) |
| Start with a goal and keep the useful actions | [AI exploration and compilation](exploration.md) |
| Update older action/locator files | [Migration guide](migration.md) |
| Write a workflow or handle an unexpected dialog | [Scenario syntax](scenario-spec.md) |
| Understand retries, recovery and quality gates | [Execution and recovery](execution.md) |
| Prepare accounts, app data and initial screens | [Repeatable device tests](device-state.md) |
| Run unattended checks | [Verification and CI](verification-and-ci.md) |
| Find out why a run failed | [Evidence and logs](evidence-and-logs.md) |
| Set up native screen or audio capture | [Capture](capture.md) |

## Reference

- [CLI commands and exit codes](cli.md)
- [Studio Workbench](studio.md) and the [legacy interface](studio-legacy.md)
- [AI providers and data sharing](ai-providers.md)
- [Architecture](architecture.md), [Studio capture](studio-capture.md) and [capture sessions](studio-capture-session.md)
- [Contributing](../CONTRIBUTING.md) and [frontend development](../studio/README.md)
