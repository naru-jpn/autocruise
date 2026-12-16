# From a goal to a reusable workflow

A trace tells you what happened on one device. A scenario describes what
you want to happen again. The difference matters most when deciding what
counts as success.

## Explore a connected app

Use a test account and a device you can safely operate. Exploration sends
real input. Choose a small goal with a result you can check. This example
assumes your app has a settings screen.

[Connect the device](README.md#device-setup), configure [local weigh](ai-providers.md#start-locally),
and open the app at a known starting screen. From your device project, run

```sh
autocruise doctor
autocruise explore "Open settings" --mode local --max-steps 10 --run-id settings-01 --trace-dir runs
```

Use a fresh run ID for each attempt. Inspect `runs/settings-01/trace.jsonl`
and the [associated frames](evidence-and-logs.md) before replaying any
actions. If exploration took a detour or ended on the wrong screen,
identify which actions to keep.

## Compile and review

```sh
autocruise compile runs/settings-01 -o scenarios/settings.yaml
autocruise lint scenarios/settings.yaml
```

Open the draft in your editor or [Studio](studio.md). Check three things.

1. **Targets.** Prefer a stable ID or a unique label. Inspect any coordinate
   taps on the target device. If the compiler cannot find a unique locator,
   use the trace to write that step by hand.
2. **Inputs.** The compiler replaces typed values with secret references
   such as `INPUT_1`. Supply them through the environment. The source trace
   can still contain the original data.
3. **Outcome.** A generated expectation marked `review: true` is a proposal.
   Choose an element that distinguishes the settings screen from the
   preceding screen. Remove the review flag once you have checked it.

For example, if your app exposes these two IDs, the reviewed steps could be

```yaml
name: Open settings
steps:
  - tap: { id: settings_button }
  - expect: { visible: { id: settings_screen } }
```

Restore the starting screen before running the scenario.

```sh
autocruise lint scenarios/settings.yaml --strict
autocruise run scenarios/settings.yaml --recovery none --ai-assert off --fail-on-unreviewed-checks
```

To repeat the original recorded actions directly, restore the starting
screen and use `autocruise replay runs/settings-01/trace.jsonl`. Use the
reviewed YAML for named inputs, reusable flows and explicit expectations.

## Practice reviewing a trace without AI

You can practice the compilation and review steps on Library. This example
gets the trace from a known scenario. It makes no model calls.

With the [Studio extra](README.md#installation) installed, start in a
directory where `library-review` does not yet exist.

```sh
autocruise demo --dir library-review --init-only
cd library-review
autocruise run scenarios/01-save.yaml --trace-dir evidence
autocruise compile evidence/*/trace.jsonl -o scenarios/draft.yaml
```

The wildcard should match just this one trace. On a second attempt,
specify the exact run directory printed by the command.

The compiler can suggest checking that a Back button is visible. Open the
second and third frames. The button is present **both before and after**
saving the book. That check would pass even if the book were never saved.

Replace the final step in `scenarios/draft.yaml` with the confirmation
that appears only after saving, keeping the indentation under `steps`.

```yaml
  - expect: { visible: { text: Saved to reading list } }
```

```sh
autocruise lint scenarios/draft.yaml --strict
autocruise run scenarios/draft.yaml --fail-on-unreviewed-checks
```

Change the expected text to `Book returned` and run again. The third step
should fail. Restore the original text before sharing the scenario.
