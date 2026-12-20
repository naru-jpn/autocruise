# Writing scenarios

A scenario describes one behavior. A flow provides reusable steps. A suite
selects tests and their execution settings. A handler responds to an
interruption that can arrive between observations.

Start with a file such as `scenarios/profile.yaml`.

```yaml
name: Open profile
steps:
  - tap: { text: Settings }
  - tap: { id: profile }
  - expect:
      visible: { text: Edit profile }
      timeout: 10s
```

Run `autocruise lint` to check the files without a device. Run
`autocruise run scenarios/profile.yaml` to execute this test.

## Handle asynchronous interruptions

An announcement can appear while the app is starting, while a test is waiting
for a control, or just after a tap. Define the response once in
`handlers/announcement.yaml`.

```yaml
name: Dismiss announcement
when:
  all:
    - visible: { id: announcement_dialog }
    - visible: { id: announcement_close }
limit: 3
timeout: 5s
steps:
  - tap: { id: announcement_close }
  - expect:
      hidden: { id: announcement_dialog }
      timeout: 3s
```

For a condition that should stop the test, put a message in `fail` instead of
supplying steps. For example, save this as `handlers/session_expired.yaml`.

```yaml
name: Detect expired session
when:
  visible: { id: session_expired }
fail: Session expired during the test.
```

Enable only the handlers you need in `autocruise.toml`.

```toml
[project]
name = "Example"
app = "com.example.tasks"

[defaults]
timeout = "5s"
recovery = "none"
ai_assert = "off"
handlers = ["session_expired", "announcement"]

[profiles.staging]
app = "com.example.tasks.staging"

[profiles.production]
read_only = true
extra_deny_words = ["Delete", "Buy"]
```

The first matching entry runs synchronously. After it completes, the engine
checks that its trigger cleared and evaluates the list again in order. One
observation serves all triggers. A successful handler counts as an interruption
and the scenario can still pass without AI. Run results list the handler name,
interrupted step, duration and outcome in `interruptions`.

- Handlers run during scenario execution, including polling and the checks
  before recovery. They cannot interrupt a device request already in flight.
  Detection depends on the interface elements exposed by the driver. Some
  operating system dialogs may be unavailable.
- A completed action stays completed. If an action reports an uncertain outcome,
  execution stops with `action_outcome_unknown`. The engine never repeats
  that action or infers success from the next screen. See [recovery](execution.md).
- Each handler defaults to three invocations per attempt. The overall limit is
  ten. A handler has five seconds by default, including its checks. These
  deadlines are checked between synchronous driver calls.
- Handlers allow deterministic actions and expectations. Nested handlers,
  includes, vision, secret input and AI recovery are unavailable inside them.
  The same read-only and locator restrictions apply.
- File placement alone never enables a handler. A scenario list replaces the
  suite list, which replaces the profile or project list. Omit the field to
  inherit. To test the announcement itself, disable interception explicitly.

```yaml
name: Show the announcement
handlers: []
steps:
  - expect:
      visible: { id: announcement_dialog }
      timeout: 15s
```

## Steps and locators

Use YAML 1.2 or equivalent JSON. Each step has one verb and can include an
optional sibling `intent` string. Duplicate keys, unknown fields, missing
variables and empty tests are invalid. The older `action` and `locator` file
format is no longer supported. See the [migration guide](migration.md).

| Verb | Example | Meaning |
| --- | --- | --- |
| `tap` | `- tap: { id: save }` | Tap a unique matching control |
| `type` | `- type: { into: focused, text: Hello }` | Type into a target or the focused field |
| `scroll` | `- scroll: down` | Scroll up or down |
| `swipe` | `- swipe: { from: { x: 0.8, y: 0.5 }, to: { x: 0.2, y: 0.5 }, duration: 300ms }` | Drag across the screen |
| `back` | `- back: {}` | Use the platform back action |
| `expect` | `- expect: { visible: { id: home } }` | Wait for a condition |
| `include` | `- include: navigation/home` | Expand a named flow |
| `vision` | `- vision: { prompt: "Is the title legible?" }` | Ask the configured vision provider when enabled |

An action locator combines all supplied fields. `id`, `text`, `role` and
`selector` match exactly. Use `contains` for a case-sensitive substring of
displayed text. A missing ID never falls back to another field. Multiple
matches for a tap or typing target fail. Use `index: 0` for the first match
in top-to-bottom, left-to-right order. Prefer a more specific locator when
possible. When exact text is missing, the failure message may suggest
a selector or substring that matches one enabled element uniquely. Review it
in Inspector. Suggestions never change the scenario or trigger a tap. Presence checks only require one match.

```yaml
name: Choose the first result
steps:
  - tap:
      role: button
      contains: Select
      index: 0
      timeout: 4s
  - expect:
      visible: { id: details }
```

### Tap position

Use a simple locator for most taps. When a control responds only in part of
its frame, add `at` to specify where to tap after finding it.

```yaml
name: Open notification settings
steps:
  - tap: { id: settings }
  - tap:
      id: notifications
      at: { x: 0.1, y: 0.5 }
  - expect: { visible: { id: notification_settings } }
```

Here the tap is 10% from the left edge and halfway down the full element,
including any portion outside the viewport. Both fractions must be finite
numbers from 0 inclusive to 1 exclusive. X increases to the right, including
in right-to-left layouts. Y increases downward. Only a locator-based `tap`
accepts `at`. This works with `--strict-locators`.

A default tap uses the center when a frame is available and can otherwise
use a driver selector. An explicit `at`, even at the center, requires a
unique enabled target and valid bounds. The runner computes the position
in logical screen units and rounds to the nearest integer (ties to even).
Both points must be inside the frame and screen, excluding the right and
bottom edges. Detected overlapping controls or a potentially blocking
dialog stop the tap. The runner never clamps a position, substitutes a
different point or resends a tap whose outcome is unknown.

The trace stores the fractions in `decision.action.at` and the computed
coordinates in `decision.action.x` and `y`. Replay recomputes the point.
Text size, translations and fixed padding can move the responsive area
within a frame. A popup can also appear between observation and input.
Check the result with an explicit `expect`.

### Screen coordinates

A `swipe` uses fractions of the full screen measured from the top left.
Each axis is in [0, 1). The duration must represent a whole number of
milliseconds from 80 through 1200. Both endpoints must remain distinct
and inside the screen after rounding on the replay device. Use `scroll`
when only direction matters. A swipe preserves the stroke, but momentum
and layout can differ between devices.

For canvas controls use `tap: { point: { x: 180, y: 420 }, reason: canvas }`.
The point uses the same screen coordinates as the driver, with the origin at
the top left. The other allowed reason, `missing_id`, is rejected by
`--strict-locators`. Coordinates and locators are mutually exclusive.

## Expectations

One condition can be `visible`, `hidden`, `app`, `min_elements`, `audio`,
`layout`, `all` or `any`. All children in one evaluation see the same screen.
Visibility means presence in the observed tree. An overlay may obscure a
control while the underlying element remains in that tree.

```yaml
name: Wait for the home screen
steps:
  - expect:
      all:
        - visible: { id: home }
        - hidden: { id: loading }
        - any:
            - visible: { text: Welcome }
            - visible: { text: Welcome back }
      for: 2s
      timeout: 15s
```

`timeout` bounds polling. Use `0s` for one check. Durations accept `ms`, `s`
and `m`. With `for`, the condition must hold at successive observations for
the specified interval. A mismatch or interruption resets the interval.
Without `for`, a hidden element can satisfy the check immediately.

```yaml
name: Check playback
steps:
  - expect:
      audio:
        active: true
        min_rms_db: -45
        save_clip: true
  - expect:
      layout:
        no_overlap: true
        not_blank: true
  - vision:
      prompt: The playback controls fit on screen.
```

Audio requires a capture source. Other audio fields are `max_rms_db`,
`max_silent_ratio` and `max_clipping_ratio`. Layout also accepts `no_offscreen`
and `max_overlap_ratio`. Blank-screen detection uses Pillow when available.
Vision is skipped by default. Use `--ai-assert on` or `diff` to enable it.
Compiled checks marked `review: true` are suggestions. Check that the condition
proves the intended behavior, edit it as needed and remove the marker.

## Flows, variables and secrets

Save reusable steps as `flows/sign_in.yaml`.

```yaml
name: Sign in
inputs:
  email:
    required: true
steps:
  - type:
      into: { id: email }
      text: "${email}"
  - type:
      into: { id: password }
      secret: TEST_PASSWORD
  - tap: { id: submit }
  - expect:
      visible: { id: home }
```

Pass a value explicitly from the calling scenario.

```yaml
name: View account
vars:
  account: alice@example.com
steps:
  - include:
      flow: sign_in
      with:
        email: "${account}"
  - tap: { id: account }
  - expect:
      visible: { id: profile }
```

Flow names resolve under `flows/` without extensions. Nested paths are allowed.
Each flow sees its own declared inputs. Optional inputs may provide a
`default`. Cycles, unknown arguments and missing required arguments fail before
device access. Override public variables with `--var account=value`.

Only `secret` reads an environment variable. Supply its name, never its value.
The value is attached to the device request only. A scenario containing a secret
requires recovery and AI checks off and cannot use triage. The whole attempt
suppresses trace events, trace files, screenshots, clips and observed texts.
The summary remains available. This protection does not extend to the device,
the application, other recording tools, or subsequent runs. Keep sensitive
data out of ordinary variables, prompts, live recordings and exploration.

## Suites and project settings

```yaml
name: Smoke
profile: staging
scenarios:
  - scenarios/auth/*.yaml
  - scenarios/profile/*.yaml
recovery: none
ai_assert: off
timeout: 5s
retries: 1
```

For execution options, CLI overrides suite, profile, project defaults and
built-in defaults, in that order. A per-step timeout overrides the default
wait. Read-only policies continue to apply. They block typing and taps on
denied text, and do not guarantee that every other action is harmless.

Project path overrides include `scenarios_dir`, `flows_dir`, `handlers_dir`,
`suites_dir`, `baselines_dir` and `runs_dir`. A scenario can specify `app`,
`platform` (`ios` or `android`), or `setup` with `relaunch` and `open_url`.
Use `autocruise schema --target scenario` for editor completion. Other targets
are `flow`, `handler` and `suite`. Run lint for checks that require the project
or cross-field validation.
