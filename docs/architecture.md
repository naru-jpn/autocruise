# Architecture

autocruise ships as one Python package. The CLI and Studio both call
[Runner](../src/autocruise/execution/runner.py) in process. A project contains
scenario files, configuration and local evidence. It needs no database or
separate autocruise worker.

## From a goal to repeatable actions

A developer can record actions in Studio, write YAML, or ask an agent to
invoke the CLI. An agent with shell access can run a reviewed scenario with
`autocruise run --json` and use the exit code and `accepted` field to decide
whether to continue. The same execution policy applies to each caller.

| Responsibility | Component | Boundary |
| --- | --- | --- |
| Observe and act | [rein](https://github.com/naru-jpn/rein) | Returns device observations and performs requested input. Library supplies a local simulator for the sample project. |
| Propose a decision | [weigh](https://github.com/naru-jpn/weigh) or another [provider](ai-providers.md) | Answers questions about a screen when a task calls for AI. |
| Coordinate and verify | autocruise | Applies the action policy, resolves targets, evaluates expectations and records outcomes. |

During [exploration](exploration.md), a model proposes actions toward a goal.
The compiler turns a trace into a draft for a human to inspect. During
replay, the scenario supplies the steps. Optional recovery may help reveal
a target within a budget. The runner still checks the original requirement.

## Follow a replay

```mermaid
flowchart LR
    CLI --> Runner
    Studio --> Runner
    Project[Project and profile] --> CLI
    Project --> Studio
    Runner --> Replayer
    Replayer --> Scenarios[Locator resolution]
    Replayer --> Device[Device driver]
    Device -->|Connected device| rein
    Device -->|Demo| Library
    Replayer --> Verification
    Replayer --> Handlers[Known interruptions]
    Replayer -.-> Recovery
    Recovery -.-> Provider[Optional AI provider]
    Verification -.-> Provider
    Provider -->|Local| weigh
    Provider -->|Remote| Remote[Configured API]
    Recovery --> Policy[Policy and budget]
    Policy -->|Allowed action| Device
    Policy -->|Recheck original target| Scenarios
    Reports --> Quality[Quality gate]
    Replayer --> Evidence
    Evidence --> Reports
    Evidence --> Review
    Review -->|Explicit patch| Scenario[Scenario file]
```

1. The caller loads a scenario or recorded trace. The scenario loader expands
   named flows under the project flows directory. It binds explicit inputs
   and retains the source of each expanded step.
2. The runner reads the selected project profile, builds the replay policy and
   opens the device, audio and requested AI clients. A session can serve multiple
   inputs. Its context manager closes resources even if setup fails partway.
3. The [replayer](../src/autocruise/execution/replay.py) observes the screen,
   resolves the current step, checks the action policy and runs the appropriate
   action or verification. Both front ends default to a five-second step wait.
   Read-only mode blocks typing and taps whose target text contains a denied word.
4. The engine emits progress events. A trace event carries a recorded action and
   the zero-based index in the expanded scenario. Several actions can belong to
   one step during recovery. Studio uses the index for progress and the trace
   number for evidence.
5. Studio saves evidence in the project's runs directory. Library also saves traces
   by default. For device replay from the CLI, use
   `--trace-dir DIR` to save traces. The CLI can also produce a JSON summary
   and JUnit XML from the final result of each input.

## Interruptions

The [observation loop](../src/autocruise/execution/interruptions.py) processes
known interruptions synchronously. Each handler has a trigger, a bounded
response or failure message, and a resolution check. Successful handling
leaves the result eligible to pass. See the [scenario guide](scenario-spec.md).

## Where AI enters

Replay defaults to `--recovery none`. Set `--recovery local` to use weigh for recovery or
`hybrid` to allow escalation to a vision provider. Visual assertions and CLI
failure triage are independent options. To run without model calls, keep
fallback at `none`, set `--ai-assert off` and omit `--triage`.

The `explore` command explores a goal using the AI router. It defaults to local
weigh and can produce a trace for `compile`.

The [provider registry](../src/autocruise/ai/registry.py) binds named
providers to decision, action, verification and triage capabilities.
Each session reuses clients. Each scenario has its own inference budget.
See [AI providers](ai-providers.md) for privacy settings and routing.

[Recovery](../src/autocruise/execution/recovery.py) changes the current device
session. For authored scenarios, a failed expectation stops the run. A missing
action target can trigger recovery after configured handlers and polling. The engine
rechecks the original locator after recovery. A model cannot complete a step.
See [execution and recovery](execution.md) for limits, retries and quality gates.

[Repair](../src/autocruise/scenarios/repair.py) changes a file only after an
explicit patch request. It replaces an existing tap locator and checks that
the rest of the parsed document stays the same. To change a step inside an
included flow, open that flow directly.

## Device capture

The [capture lifecycle](capture.md) describes the internal provider API,
independent video and audio subscriptions, and teardown guarantees.
Studio reserves each resolved device before opening replay audio.
The same coordinator serves Workbench and legacy replay.
The [Studio integration plan](studio-capture-session.md) covers device
ownership, execution handoff, preview delivery and recovery.

## Open engineering questions

- **Dialog ownership.** Before enabling automatic dismissal on real devices,
  verify that rein can expose a stable link between a modal and its controls
  on iOS and Android. Test duplicate labels, disabled controls and controls
  behind the modal. Keep using explicit handlers when ownership is unknown.
- **Device latency.** Measure observation, screenshot, polling and handler
  times on real devices. Compare median and p95 latency with delayed popups
  before changing the polling interval or separating image capture.
- **Local inference.** Compare the weigh server and in-process inference on
  the same observations with both built-in models. Record cold start, warm
  latency, peak memory and decision accuracy before changing the integration.
- **Recovery reliability.** Measure incorrect actions, missed recoveries and
  timeouts with real models. Recheck confidence thresholds whenever the set
  of allowed actions changes. Include late responses from slow providers.

## Source map

All paths below are relative to [src/autocruise](../src/autocruise/).
The Python modules are internal implementation details. Integrations should
use the CLI, scenario files and reports.

| Package | Responsibilities |
| --- | --- |
| `cli`, `studio` | Commands, HTTP routes, job progress and static browser assets |
| `project` | TOML profiles, paths, project creation and registry |
| `core` | Shared models, IDs, text normalization and audio encoding |
| `scenarios` | Loading, compilation, linting, suites, locator resolution and reviewed patches |
| `execution` | Session lifetime, replay, policy, retry, recovery and events |
| `devices` | Device protocol, rein client and audio capture |
| `verification` | Screen expectations, layout checks, audio checks and baselines |
| `ai` | Decision protocols, context, routing and provider adapters |
| `evidence` | Trace files, frames, clips and review state |
| `reporting` | Diagnostics, summaries and JUnit output |
| `learning` | Exporting training data and building weigh training commands |

## Development

```sh
uv sync --extra dev
uv run --extra dev pytest -q
uv run --extra dev ruff check src tests
uv run --extra dev ruff format --check src tests
```

Unit tests exercise individual decisions and checks. Integration tests compare
CLI and Studio results with a simulated device. The end-to-end CLI test starts
a subprocess and creates and lints a project without device access.

The base install supports deterministic replay. The `studio` extra adds FastAPI
and Uvicorn. The `openai` extra adds the SDK for OpenAI-compatible endpoints,
including Gemini. Anthropic uses HTTP directly. Use `all` for both extras.
Use `dev` for development and tests.

## Distribution

Build both archives with `uv build`. The wheel includes the Python package,
the prebuilt Workbench and its third-party notices, the legacy UI and the
Swift source used by iOS capture. Installing the CLI does not install the
Studio server dependencies. Installing Studio does not require Node.js.

The source archive also includes the Python tests, documentation, lockfile
and Studio sources, tests and build tools. Device experiments live in the
repository only. CI installs the source archive and the wheel in separate
environments outside the checkout to exercise both entry points.

## Studio API

Workbench uses an internal API mounted at `/api/v1`. Its OpenAPI document
is available locally at `/api/v1/openapi.json`. The version separates it
from the original Studio routes. Compatibility for external clients is
not guaranteed. One server instance binds v1 to one project at startup.

The Studio server accepts loopback requests with a local Host and checks
browser origins. Workbench obtains a per-process bearer token through
`GET /bootstrap` with the `X-Studio: workbench` header. It keeps the token
in memory. This guards against cross-origin browser requests. Local
processes can also request a token, so run Studio on a trusted machine.
Legacy routes still serve the original UI and do not use the v1 token.

- `GET /project` returns the project name, app and active profile.
- `GET /project/tree` lists relative document paths and kinds without
  loading each document or looking at runs.
- `GET /documents/{path}` returns source, revision and diagnostics, including
  source with syntax errors. Paths are relative to the project directory.
- `POST /documents/validate` checks a draft without writing it. Scenarios
  resolve dependencies against the saved project. Standalone flow, suite and
  handler checks validate their document structure.
- `PUT /documents/{path}` validates an existing file and requires its quoted
  ETag in `If-Match`. Missing and stale revisions return 428 and 412 respectively.
  Writes within this API instance are serialized. The server rechecks the
  revision immediately before replacing the file atomically. External writers
  can still race that last check. The document source is returned verbatim.
  Keep credentials in environment variables.
- `GET /runs` sorts trace paths by modification time and reads summaries only
  for the requested page. Follow `next_offset` until it is null. A page can
  contain fewer than `limit` records if traces are unreadable. A failed test
  is a normal run result.

See [frontend development](../studio/README.md) for type generation and
[the API integration tests](../tests/integration/test_studio_api.py) for examples.
