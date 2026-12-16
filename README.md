# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/ink-dark.svg"><img src="docs/assets/ink.svg" width="40" height="40" alt=""></picture> autocruise

**Mobile automation for humans and AI agents.**

Automate iOS and Android apps with readable YAML. Record actions in Studio or explore with AI.

![A sailboat crossing the water at sunset](docs/assets/passage.svg)

[Quickstart](docs/quickstart.md) · [CLI](docs/cli.md) · [Studio](docs/studio.md) · [Scenarios](docs/scenario-spec.md) · [Architecture](docs/architecture.md)

## Try Library

Save a book on a simulated bookshelf. You can run the whole workflow locally
without a phone, a model, or an API key.

From a checkout with Python 3.12+ and [uv](https://docs.astral.sh/uv/) installed, run

```sh
uv sync --locked --extra studio
uv run --no-sync autocruise demo
```

Open [Studio](http://127.0.0.1:7300/), choose **01-save.yaml**, and click **Run**.
Then try **Step** twice. Select the first row to see how tapping the cover
opened the book. Click **Step** again to verify that the book was saved.

[Record your own workflow or connect a device →](docs/quickstart.md)

## Explore. Automate. Verify.

![Recording in Studio and exploring with AI lead to the same workflow. Review the YAML, replay it, and check the result.](docs/assets/routes.png)

- **Know the steps?** [Record your actions](docs/studio.md#record-a-scenario) or write a scenario by hand.
- **Know the goal?** [Let AI explore](docs/exploration.md) a connected app and compile the recorded actions into a draft.
- **Know what success looks like?** Add an expectation. Check the result every time you replay the workflow.

Keep the reviewed scenario in Git. A teammate, a CI job, or an agent with
shell access can run it without asking a model to rediscover the steps.

## A workflow you can read

![The Library scenario taps Passage, taps Save and checks the confirmation. The screen shows Saved to reading list.](docs/assets/library.png)

The two taps describe what to do. The last line describes what must be true.
The [complete scenario](src/autocruise/demo/example/scenarios/01-save.yaml)
uses the same format as a workflow for a connected device.

From the Library project directory printed by the demo, with `autocruise`
on your PATH, run

```sh
autocruise run scenarios/01-save.yaml --json
```

Use [Studio](docs/studio.md) to compare observations and investigate a
failed step. Use the [CLI](docs/cli.md#output-and-ci) to run suites, read
structured results, and produce JUnit reports. Both use the same runner.

## How it works

**autocruise** decides which actions may run, checks expectations, and
records what happened. Two independent projects provide device access and
optional local inference.

| Component | Role | When you need it |
| --- | --- | --- |
| [rein](https://github.com/naru-jpn/rein) | Reads the screen and sends actions to iOS and Android | When working with a connected device |
| [weigh](https://github.com/naru-jpn/weigh) | Makes local decisions from images and text on Apple Silicon | When using local AI for exploration or recovery |

**Deterministic by default. Intelligent on demand.** If a target is missing,
[optional recovery](docs/execution.md) can help reveal it. The original step
still has to run. A successful run that needed recovery reports `recovered`,
so CI can decide whether to accept it.

[AI settings](docs/ai-providers.md) control which providers can receive
requests and whether images may leave the machine. Keep [run evidence](docs/evidence-and-logs.md)
private when it contains app data.

## Documentation

- [Installation and device setup](docs/README.md#installation)
- [From an AI goal to a reviewed scenario](docs/exploration.md)
- [Verification and CI](docs/verification-and-ci.md)
- [All guides and references](docs/README.md)

[Contributing](CONTRIBUTING.md) · [MIT License](LICENSE)
