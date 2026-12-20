# autocruise CLI

Run `autocruise --help` to list commands, `autocruise <command> --help` for
options and `autocruise --version` for the installed version. When working
from a checkout, use `uv run --project /path/to/autocruise autocruise ...`
from the directory containing your test project.

For optional device and AI support, see [setup, updates and removal](tools.md).
Run `autocruise setup` to choose tools or `autocruise uninstall` to remove them.

## Choose an input

| What you have | Command | What happens |
| --- | --- | --- |
| A test project | `autocruise run` | Run the configured scenarios directory |
| One scenario | `autocruise run scenarios/login.yaml` | Execute the steps in the file |
| A test suite | `autocruise run suites/smoke.yaml` | Expand its patterns and apply its policy |
| A goal | `autocruise explore "Open settings"` | Ask AI to operate the device and save a trace |
| A recorded run | `autocruise replay .autocruise/runs/example` | Execute the actions from a trace |

## Try Library

Run `autocruise demo`. The command starts
Workbench on port 7300 with a local, simulated bookshelf. Use `--port` to
choose another port. The project lives at `~/.autocruise/library`.
Reopening the demo keeps edits. Each replay starts with an empty reading list.

For a terminal-only trial with the same extra installed, choose a new directory.

```sh
autocruise demo --dir library-demo --init-only
cd library-demo
autocruise run
```

Both scenarios should pass. Demo runs store evidence in `.autocruise/runs`.
The demo never needs a connected device, rein or an AI provider.

## Create a project

```sh
autocruise init e2e --name sample --app com.example.tasks --example
cd e2e
autocruise studio
```

`init` defaults to the `e2e` directory. It creates a manifest, a `scenarios/`
directory and a local `.gitignore`. With `--example`, it adds `01-smoke.yaml`
without overwriting an existing file. The example checks the configured app
and waits for at least one screen element. Without an app ID, open the app
manually first. Replace the element count with an expectation specific to
your screen. Omit `--example` for an empty project. See the
[scenario reference](scenario-spec.md) for the file formats.

Studio listens on `127.0.0.1:7300` by default.
Open [Workbench](http://127.0.0.1:7300/) or the [legacy UI](http://127.0.0.1:7300/legacy).
Use `--host` and `--port` to change the local address. Studio accepts loopback connections only. The options `--scenarios-dir`,
`--runs-dir` and `--weigh-dir` override workspace paths.

## Run a test or suite

```sh
autocruise run scenarios/login.yaml --var USER=alice
autocruise run scenarios/checkout/ --profile staging
autocruise run suites/smoke.yaml --recovery none --ai-assert off
```

Preview the plan with `autocruise run suites/smoke.yaml --dry-run`. This
resolves profiles, variables, flows, setup actions, timeouts and handlers.
It checks required environment variables and credentials locally. It never
opens a device session or calls an AI provider. Screen-dependent checks
such as target visibility still require a real run.

Use `--dry-run --json` for a machine-readable plan with `status: planned`.
The plan omits typed values, secret values and deep-link URLs. Exit code 0
means preparation succeeded. Run reports, JUnit and traces require execution.

Both `run` and `lint` accept multiple paths. Directories are searched recursively
for YAML and JSON files in sorted path order. A file with `steps` defines a
scenario. A file with `scenarios` defines a suite. Keep unrelated files out of
these directories. The same scenario can run more than once if you select
overlapping inputs. An empty selection fails before connecting to a device.

Suite patterns under the configured suites directory resolve from the project
root. A standalone suite resolves patterns from its containing directory.
An explicit `--profile` takes precedence over the suite profile, then
`AUTOCRUISE_PROFILE`, then the default profile.

| Option | Behavior |
| --- | --- |
| `--var KEY=VALUE` | Override a variable. Repeat for additional values. |
| `--retries N` | Retry eligible first-step failures up to N times. Default 0 unless configured. |
| `--strict-locators` | Reject coordinate taps outside canvases. |
| `--step-wait SECONDS` | Wait for a step to become actionable. Default 5 unless configured. |
| `--read-only` | Block typing and taps matching denied words. Other actions remain possible. |
| `--recovery none\|local\|hybrid` | Override the suite recovery policy. Default none for individual scenarios. |
| `--max-recovery-steps N` | Limit recovery actions per step across attempts. Default 3. |
| `--ai-assert off\|diff\|on` | Skip visual AI checks, check changed screens or check every visual assertion. |
| `--triage` | Ask the configured triage provider to analyze failures. |

Suite files use `recovery: none`, `recovery: local` or `recovery: hybrid`. CLI flags override the corresponding
suite settings. Visual checks can also be enabled in a profile. For a run
without AI requests, specify `--recovery none --ai-assert off` and omit
`--triage`. Normal output shows effective settings before execution.

## Explore, compile and replay

See the [review walkthrough](exploration.md) for a complete example.
Exploration defaults to local weigh. Set up [AI providers](ai-providers.md)
to change the route. Remote text and image requests require separate permissions.

```sh
autocruise explore "Open settings" --mode local --run-id example --trace-dir runs
autocruise compile runs/example -o scenarios/settings.yaml
autocruise lint scenarios/settings.yaml
# Review the draft and restore the starting screen before running it.
autocruise run scenarios/settings.yaml
```

- `explore` accepts `--mode local|remote|hybrid`, `--max-steps` (default 30),
  `--stuck-threshold`, `--grid [SIZE]` and `--run-id`. Choose a fresh run ID
  or omit it for automatic generation.
- `compile` accepts multiple traces or run directories in order. Use `--name`
  and `--app` to override scenario metadata. Typed values become `secret: INPUT_1`,
  `secret: INPUT_2` and so on. Review all steps and supply the values before use.
- To replay the recorded actions directly, use `autocruise replay runs/example/trace.jsonl`
  from the original starting screen. The command accepts JSONL files and run directories. It supports the same
  recovery and output options as `run`. Variables, strict locators and retries
  are specific to scenario execution.
- `lint` checks locator quality without a device. Add `--strict` to exit with
  status 1 on warnings, including unreviewed checks and missing expectations.
  Run `autocruise lint scenarios suites --strict --json` to collect errors
  across directories, unmatched suite patterns and individual suite members.
  The JSON contains `ok`, `errors` and per-scenario `reports`. Valid files
  still receive reports when another file fails. Overlapping selections
  are checked separately because suites can apply different profiles.
  Without `--json`, errors go to stderr and locator reports to stdout.
- `schema --target scenario` prints JSON Schema. Other targets include `suite`, `handler` and `flow`.
  Add `-o FILE` to write it to disk.

## Connections and credentials

Use `--serial` to select a device, `--app` for a bundle or package ID and
`--rein-url` for the device server. Set `REIN_SERVE_TOKEN` for authentication.
The project can supply server URLs. `REIN_URL` and `WEIGH_URL` provide defaults
when the manifest omits them. Use `--weigh-url` and `--weigh-model` to override
the local server and model.

| `--provider` | Environment variable | Extra |
| --- | --- | --- |
| `openai` (default) | `OPENAI_API_KEY` | `openai` |
| `gemini` | `GEMINI_API_KEY` | `openai` |
| `anthropic` | `ANTHROPIC_API_KEY` | Base install |
| `openai-compatible` | Optional named variable | Base install |

Use `--model` when selecting a provider without a named route. For a custom
endpoint, use `--provider openai-compatible --base-url URL --model MODEL`.
The `all` extra includes Studio and the OpenAI SDK.

Run `autocruise doctor` to check the project, device and provider settings.
Add `--test-ai` for synthetic inference requests that may incur charges.
Add `--devices` for [device and host checks](tools.md#check-device-readiness).
Use `--serial SERIAL` to check one device. All modes support `--profile` and `--json`.

## Output and CI

```sh
autocruise run suites/smoke.yaml --junit reports/smoke.xml --report reports/run.json
autocruise run --json > summary.json
autocruise run scenarios/login.yaml --trace-dir evidence --verbose
```

The three execution commands share these options.

| Option | Output |
| --- | --- |
| `--verbose` | Individual actions on stderr and a readable summary on stdout |
| `--quiet` | Only failures on stderr |
| `--json` | A single JSON summary on stdout for completed runs, including test failures |
| `--no-color` | Disable terminal colors. The `NO_COLOR` environment variable also works. |
| `--report FILE` | Save the JSON summary, independently of terminal output |
| `--junit FILE` | Save JUnit XML |
| `--trace-dir DIR` | Store evidence under a separate run ID for each attempt |

Choose at most one of `--verbose`, `--quiet` and `--json`. Reports contain the
final outcome for each input, with earlier failures in `previous_attempts`.
Use `status` for the test outcome and `accepted` in the JSON summary for CI.
See [Execution and recovery](execution.md) for the quality flags and metrics.
Exploration saves traces by default. Library saves traces by default too. For
device runs and trace replay, request them with `--trace-dir DIR`. See [evidence and logs](evidence-and-logs.md) for audio options.

Exit code 0 means every test and quality gate passed. Code 1 signals a
failed test, rejected quality gate, invalid file or execution error. Code 2
signals invalid command syntax. Startup errors go to stderr. With `--json`,
errors after argument parsing also include a structured `failure` on stdout.

## Diagnostics and training data

```sh
autocruise report missing-ids scenarios/login.yaml -o reports/ids.html
autocruise export weigh .autocruise/runs/ -o training.jsonl --only-succeeded
```

The missing-ID report accepts a scenario or trace input. Choose
`--format html|md|json` or use the output extension. Add `--weak-only` for
coordinate-dependent steps or `--runs-dir` to locate recorded screenshots.
Training export accepts run directories and supports `--source-filter all|local|remote`,
`--include-errors` and `--source-name`. Review traces for sensitive data before sharing.
