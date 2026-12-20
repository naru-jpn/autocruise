# Repeatable tests on a real device

A scenario should pass on its own, immediately after another test, and on a
second run. Start with one observable precondition and a dedicated test
account. A passing step that merely counts elements cannot tell whether the
right user or screen is active.

## Choose a starting state

| State | Prepare before the run | Verify in the scenario |
| --- | --- | --- |
| Device | Reserve one serial, unlock it and set the expected locale and orientation. | Check the foreground app and a stable screen ID. |
| Session | Use a signed-out fixture for login or a dedicated signed-in account for browsing. | Check a sign-in form or a test-only account marker. |
| Data | Seed a known item with a test fixture or a staging API. Give each worker its own records. | Check the expected item and its initial status. |
| Permissions | Decide whether to grant access in advance or test the prompt itself. | Verify the expected UI after the prompt. |
| Network | Select the test backend and wait for fixture creation to complete. | Wait for loaded content with a bounded timeout. |

Library resets its simulated bookshelf on each run. Real devices retain
local and server state across runs. Normal activation can resume the previous
screen. `setup.relaunch` terminates and activates the app. It does not clear
storage, sign out the user, revoke permissions or reset server data.
`setup.open_url` opens a link after activation. Use a test route that cannot
submit a transaction. Never put credentials in the link.

## Check the starting screen before interacting

Replace the example package and IDs with values from Studio Inspector.
In `autocruise.toml`, add a profile for the test build.

```toml
[profiles.staging]
app = "com.example.tasks.staging"
read_only = true
recovery = "none"
ai_assert = "off"
retries = 0
```

Save this shared precondition in `flows/ready.yaml`. All conditions must
match the same observation. A missing fixture should fail here, before a tap.

```yaml
name: Verify the staging task list
steps:
  - expect:
      all:
        - app: com.example.tasks.staging
        - visible: { id: task-list }
        - visible: { id: test-account }
      timeout: 10s
```

In `scenarios/list.yaml`, check the item prepared by the fixture.

```yaml
name: Find the seeded task
setup: { relaunch: true }
steps:
  - include: ready
  - expect: { visible: { id: task-fixture-001 } }
```

Run from the project root. Replace `SERIAL` with the reserved device ID.
Use the same profile for planning and execution. Check the app ID in the
plan, especially if the scenario or CLI also specifies an app.

```sh
set -e
autocruise doctor --devices --serial SERIAL --profile staging
autocruise lint scenarios/list.yaml --strict
autocruise run scenarios/list.yaml --profile staging --serial SERIAL --dry-run
for attempt in 1 2; do
  autocruise run scenarios/list.yaml --profile staging --serial SERIAL \
    --report "reports/list-$attempt.json"
done
```

Read-only mode blocks typing and taps matching denied words. Other actions
can still change state, including app activation and deep links. Review
the [execution policy](execution.md) and use a dedicated test environment.

## Recover after an interrupted run

1. If the first expectation fails, check the selected build, account and
   fixture before increasing the timeout. Inspect the device in Studio.
2. If a test creates data, record its test-owned ID outside the app.
   Use a cleanup step that runs even after failure and only removes that
   run's records. Make setup safe to repeat if cleanup was interrupted.
3. Verify the initial state again before rerunning. Automatic retries are
   limited to eligible early failures. Scenarios with `relaunch` or
   `open_url` do not automatically retry. Never blindly repeat an action
   whose outcome is unknown.
4. If a scenario passes alone but fails in a suite, run it immediately
   after its predecessor and compare their ending and starting screens.
   Move shared setup into a flow or a fixture. Avoid order-dependent tests.

See [CI and reports](verification-and-ci.md) for device reservation and
[secret input](scenario-spec.md#flows-variables-and-secrets) for account credentials.
