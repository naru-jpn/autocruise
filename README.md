# <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/passage-mark-dark.svg"><img align="absmiddle" src="docs/assets/passage-mark.svg" width="44" height="44" alt=""></picture> autocruise

**Mobile automation for humans and AI agents.**

Automate iOS and Android apps with readable YAML. Record actions in Studio,
write the steps yourself, or give AI a goal and review the steps it finds.
Run the same scenario from Studio, a terminal, or CI.

![A sailboat crossing the water at sunset](docs/assets/passage.svg)

## Installation

Install the CLI and Studio from [PyPI](https://pypi.org/project/autocruise/)
with [uv](https://docs.astral.sh/uv/):

```sh
uv tool install --python 3.12 autocruise
autocruise --version
```

You can run `autocruise` from any directory. Try the [Library demo](#quick-start)
without a phone, a local AI model, or an API key. Device automation and local AI
are optional.

To work on autocruise itself, see the [contributing guide](CONTRIBUTING.md).

### Uninstall

Stop Studio with Ctrl+C. If you installed optional tools with `autocruise setup`,
run `autocruise uninstall` first to remove them. Then remove the CLI and Studio.

```sh
uv tool uninstall autocruise
```

This removes the command and its isolated environment. Your projects,
scenarios and run history stay on disk, including the Library demo in
`~/.autocruise/library`. Shared model caches and independent installations stay intact.

## Quick start

Launch Studio with Library, a simulated bookshelf that runs locally:

```sh
autocruise demo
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

To run the same scenario from a second terminal, switch to the default
Library project directory and run the YAML file.

```sh
cd ~/.autocruise/library
autocruise run scenarios/01-save.yaml --json
```

An agent or CI job can read the `accepted` field in the JSON result or
check the exit code. Exit code 0 means the scenario and its quality gates
passed.

## Device setup

Run `autocruise setup --device` to install [rein](https://github.com/naru-jpn/rein)
and Android live video support. You can also [use an existing rein server](docs/tools.md#device-automation).
Run [`autocruise doctor --devices`](docs/tools.md#check-device-readiness) to check connected devices and host prerequisites.
Managed tools start on demand. No separate Homebrew installation is required.

For a physical iPhone, [set up the iOS agent in Studio](docs/tools.md#physical-iphone) or use the CLI.
[Prepare your device](docs/README.md#device-setup), then
[create a project for your app](docs/quickstart.md#connect-your-own-app).

- **Record actions.** [Use Studio](docs/studio.md#record-a-scenario) to
  turn taps and swipes into YAML, then add expectations.
- **Explore with AI.** [Give autocruise a goal](docs/exploration.md),
  compile the recorded actions into a draft, and review the result.

AI is optional. Run `autocruise setup --ai` to install [weigh](https://github.com/naru-jpn/weigh)
on Apple Silicon or [configure a remote provider](docs/ai-providers.md).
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
