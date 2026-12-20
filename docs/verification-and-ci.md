# Verification and CI

A successful tap tells you that an action ran. An expectation tells you
whether the app reached the state you wanted. In [Library](quickstart.md),
the Back button is visible both before and after saving. The confirmation
appears only after Save.

```yaml
- expect: { visible: { text: Saved to reading list } }
```

Prefer a stable identifier for the target and an observable change for
the outcome. Use a [vision check](scenario-spec.md) for a visual property
that the element tree cannot express. Configure a [provider](ai-providers.md)
and decide whether a skipped check should fail the job.

## Run the project suite

From a fresh Library project with the [CLI installed](README.md#installation),
run the following in a shell. For your own project, prepare the device,
[account and initial app state](device-state.md) first. Reserve the device for the job.

```sh
set -e
mkdir -p reports
autocruise lint scenarios --strict
autocruise run --recovery none --ai-assert off --fail-on-recovery \
  --report reports/run.json --junit reports/results.xml
```

Strict lint catches warnings such as missing expectations or generated
checks awaiting review. The example suite needs no AI. If your scenarios
require vision, choose the appropriate AI mode and add
`--fail-on-skipped-checks` to guard against missing verification.

## GitHub Actions template

Copy [autocruise.yml](examples/autocruise.yml) to
`.github/workflows/autocruise.yml` in a repository with `autocruise.toml`
and `scenarios/` at the root. The example pins the published CLI so it can
run independently of a source checkout. Change both scenario selections
if you use a different folder or choose a suite.

1. Pull requests run strict lint on a hosted Linux runner without devices
   or credentials. Fix warnings before merging.
2. Reserve an Apple Silicon Mac runner in a trusted private repository.
   Prepare the [device and managed tools](tools.md) as the runner account.
   Install the app, unlock the phone and check `autocruise rein devices`.
   Restrict runner access to trusted workflows. Keep untrusted pull request
   code off the device runner.
3. Configure a protected `mobile-lab` environment restricted to your trusted
   `main` branch. Set its variable `DEVICE_SERIAL` to the selected serial.
   Adjust the branch guard and runner labels together if needed.
4. Choose **Mobile smoke tests → Run workflow** on main. The device job
   waits for lint and uses a single concurrency group. It runs every selected
   scenario with AI and retries disabled. Use dedicated test data and
   review the actions before allowing real input.

The job attempts to upload JSON and JUnit results even on test failure.
Setup failures may leave no reports. Review access to artifacts because
reports can include device identifiers and on-screen content. The template
does not upload screenshots or traces. For login tests, pass test credentials
as environment secrets only to the trusted execution step.

## Decide what CI accepts

Use the process exit code for the job and the JSON report for details.
A run can succeed after recovery and still fail a quality gate. Check
`accepted` when consuming results programmatically. A rejected recovery
appears as a `QualityGate` failure in JUnit.

- Use `--fail-on-retry` to flag a pass that needed another attempt.
- Use `--fail-on-unreviewed-checks` for scenarios produced by
  [compilation](exploration.md).
- See [execution profiles](execution.md) for project-wide defaults and
  [CLI output](cli.md#output-and-ci) for exit codes.

## Investigate a failure

Reproduce a single case with `autocruise run scenarios/01-save.yaml --json`.
For example, change the expected confirmation in a copy to `Book returned`.
The taps still run, but step 3 reports `expect_failed` and the command exits
with status 1. Restore the original expectation after the experiment.

If a target is hard to locate, generate a report for the app team.

```sh
autocruise report missing-ids scenarios/01-save.yaml -o reports/ids.html
```

Keep reviewed scenarios and shared configuration in version control.
Collect reports even on failed jobs, restrict artifact access and set a
retention period. Inspect [evidence](evidence-and-logs.md) for private data
before sharing a report.
