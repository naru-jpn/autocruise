# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/passage-mark-dark.svg"><img align="absmiddle" src="docs/assets/passage-mark.svg" width="44" height="44" alt=""></picture> autocruise

**Mobile automation for humans and AI agents.**

Automate iOS and Android apps with readable YAML. Record actions in Studio,
write the steps yourself, or give AI a goal and review the steps it finds.
Run the same scenario from Studio, a terminal, or CI.

![A sailboat crossing the water at sunset](docs/assets/passage.svg)

## Installation

Install [uv](https://docs.astral.sh/uv/) and use Python 3.12 or later.
To install the CLI and Studio from source, run

```sh
git clone https://github.com/naru-jpn/autocruise.git
cd autocruise
uv sync --locked --extra studio
```

For a CLI-only installation, omit `--extra studio`. The demo below uses Studio.

## Quick start

Try Library, a simulated bookshelf that runs locally without a phone,
a model, or an API key.

```sh
uv run --no-sync autocruise demo
```

Open [Studio](http://127.0.0.1:7300/), select **01-save.yaml**, and click
**Run**. You should see **Passed** after three steps.

## Usage

Here is the [Library scenario](src/autocruise/demo/example/scenarios/01-save.yaml)
you just ran.

```yaml
name: Save a book
steps:
  - tap: { id: book-passage }
  - tap: { id: save-book }
  - expect: { visible: { text: Saved to reading list } }
```

The first two steps open *Passage* and tap Save. The last step checks that
the app confirmed the save. If the confirmation never appears, the scenario
fails even when both taps succeeded.

To run the same scenario from a second terminal, start in the autocruise
checkout and use the default Library project directory.

```sh
source .venv/bin/activate
cd ~/.autocruise/library
autocruise run scenarios/01-save.yaml --json
```

An agent or CI job can read the `accepted` field in the JSON result or
check the exit code. Exit code 0 means the scenario and its quality gates
passed.

## Device setup

[Install rein](https://github.com/naru-jpn/rein) to read the screen and
send input to a connected iPhone or Android device. Then
[create a project for your app](docs/quickstart.md#connect-your-own-app).

- **Record actions.** [Use Studio](docs/studio.md#record-a-scenario) to
  turn taps and swipes into YAML, then add expectations.
- **Explore with AI.** [Give autocruise a goal](docs/exploration.md),
  compile the recorded actions into a draft, and review the result.

AI is optional. Use [weigh](https://github.com/naru-jpn/weigh) for local
inference on Apple Silicon or [configure a remote provider](docs/ai-providers.md).
Keep reviewed scenarios in Git so teammates and agents can replay them
without repeating exploration.

## Documentation

- [Quick start](docs/quickstart.md) and [Studio](docs/studio.md)
- [Scenario syntax](docs/scenario-spec.md) and [CLI reference](docs/cli.md)
- [Execution and recovery](docs/execution.md), [verification and CI](docs/verification-and-ci.md), and [run evidence](docs/evidence-and-logs.md)
- [Architecture](docs/architecture.md) and [all guides](docs/README.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, tests, and
pull request guidelines.

## License

[MIT](LICENSE)
