# Execution and recovery

A test can recover from a missing button. It must still press that button and
pass every enabled check. The same rule applies in Studio and the CLI.

```sh
autocruise run scenarios/search.yaml --recovery local --trace-dir runs
autocruise run suites/smoke.yaml --profile release --report reports/run.json --junit reports/run.xml
```

## What happens when a target is missing?

1. The engine observes the screen, processes [known interruptions](scenario-spec.md)
   and waits for the original locator. A disabled control can become enabled.
   An ambiguous match fails immediately.
2. If a tap or text input target is still absent, optional recovery can ask
   weigh for a proposal. Hybrid mode can escalate to a remote model and send
   screen data. Recovery defaults to off.
3. The engine checks the proposal against the allowlist. It observes again
   before acting. If the target appeared, it discards the proposal. If the
   screen changed, the old proposal expires.
4. After an allowed action, the engine observes again and resolves the original
   locator. A model's `done` response or a visible target from the next step
   cannot advance the test.

Only vertical scrolling and verified dialog dismissal are eligible. Dismissal
requires exactly one dialog, an explicit parent link to a uniquely labeled
close, cancel or dismiss button and a unique selector. Current flat rein
snapshots lack this link, so use a handler for known popups. A model's
alternative target may appear in `recovery.suggested_locator` for manual review.
Recovery never changes a file, enters text, goes back or launches an app.

Read-only mode disables AI recovery. Failed expectations, visual checks,
crashes, lock screens, handler errors and uncertain action outcomes stop
execution. A verification timeout cannot trigger recovery. The separate
`explore` command has a broader action set for discovering workflows.

## Configure a project

The following `autocruise.toml` uses the built-in limits and adds a strict
release profile. Enable recovery per run or change `defaults.recovery` to
`"local"` or `"hybrid"`.

```toml
[defaults]
recovery = "none"
retries = 0
timeout = "5s"

[recovery]
allow = ["dismiss", "scroll"]
max_steps = 3
max_attempts = 2
timeout = "10s"
scenario_max_steps = 10
scenario_timeout = "30s"

[quality]
fail_on_recovery = false
fail_on_retry = false
fail_on_skipped_checks = false
fail_on_unreviewed_checks = false

[profiles.release.quality]
fail_on_recovery = true
fail_on_retry = true
fail_on_skipped_checks = true
fail_on_unreviewed_checks = true
```

The step wait and recovery timers are independent. A recovery attempt starts
when the engine asks for assistance. A changed screen can require another
attempt. Recovery time includes inference and re-observation. Limits accumulate
across re-entry and retries. Repeated actions or an unchanged UI stop recovery
early. Providers receive the remaining time. Synchronous I/O can finish after
the deadline, in which case a late proposal is discarded.

`--retries N` applies to the entire scenario. Only a missing first target or
a temporary observation or recovery-provider failure before interaction is
eligible. A handler, relaunch, deep link, secret input or previous device
action rules out a restart. Each attempt has its own run ID and, when enabled,
evidence directory. A retry never erases a previous failure.

## Interpret the result

| Status | Meaning |
| --- | --- |
| `passed` | The test completed without applying AI recovery. A handler or visual check may have run. |
| `recovered` | The test completed after at least one AI recovery action. |
| `failed` | Execution stopped or a check failed, even if a recovery action ran earlier. |

A quality gate can reject a successful test. For example, running with
`--fail-on-recovery` can produce `status: recovered`, `succeeded: true`,
`quality.passed: false` and exit code 1. JUnit records a `QualityGate` failure
and keeps the test status in the testcase properties. The other CLI switches
are `--fail-on-retry`, `--fail-on-skipped-checks` and
`--fail-on-unreviewed-checks`. Profile settings override individual project
settings. CLI flags enable the corresponding checks.

In the version 3 JSON report, use the top-level `accepted` for the combined
decision. Each entry in `results` includes the following fields.

- `attempts` includes the initial run. `previous_attempts` contains earlier
  run IDs, failure details, metrics and evidence paths.
- `failure` gives the category, stable code, message, expanded step number,
  source file and position, locator and recovery eligibility when applicable.
- `verification` counts passed, failed and skipped scenario checks. Visual
  checks disabled by `off` or skipped by `diff` count as skipped.
  `review_steps` identifies generated expectations still marked for review.
- `interruptions` records deterministic handler activity. `recovery` records
  attempts, actions, model calls and elapsed time in the final attempt.
- `metrics` totals all attempts. Observation, action, waiting, handler and
  inference times are exclusive. Handler time includes its device calls.
  Counters include those calls. Total time also includes orchestration and
  trace work. Recovery duration overlaps these timings. Do not add it again.
  Connection setup and optional post-run triage are outside replay metrics.
