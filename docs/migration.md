# Migrating legacy YAML

If lint or Studio reports a legacy document, work on a copy or a branch.
Keep the original tests until each replacement checks the same outcome.
Use `autocruise lint scenarios suites` to find incompatible files in one pass.
Lint never rewrites your files.

## Scenarios and flows

Remove the top-level `schema_version`. Put the action verb directly on
each step. Move the locator under that verb. Keep `intent` alongside it.

An older scenario might contain these steps.

```yaml
steps:
  - action: include
    include: ../flows/to_home.yaml
  - action: tap
    locator: { id: save }
  - action: assert
    expect: { any_text: [Saved, Done] }
```

Save the following scenario under `scenarios/` after converting
`flows/to_home.yaml` to the same step syntax.

```yaml
name: Save an item
steps:
  - include: to_home
  - tap: { id: save }
  - expect:
      any:
        - visible: { text: Saved }
        - visible: { text: Done }
```

- Resolve flow names from the project's flows directory. Omit the extension.
  Keep app and platform settings on the scenario.
- For `wait_for`, use an `expect` with a duration such as
  `- expect: { visible: { id: home }, timeout: 5s }`.
- Review locator fields in Inspector. All fields must match. Remove recorded
  geometry such as `frame`. Check whether a label needs `text`, `contains`
  or the exact driver `selector`.
- Preserve simultaneous requirements with `all`. For example, combine
  `app`, `layout: { not_blank: true }` and the group of text alternatives
  under one `all`. Review audio, layout and timing checks individually.

## Suites

Remove `schema_version`. Choose a `recovery` policy in place of `fallback`
(`none`, `local` or `hybrid`). Convert `step_wait_sec: 3` to `timeout: 3s`.
Use `autocruise schema --target suite` to check the supported fields.

```yaml
name: Smoke
recovery: none
timeout: 3s
scenarios:
  - scenarios/*.yaml
```

## Verify the migration

Run these checks from the project root without a device. Substitute your suite path.

```sh
autocruise lint scenarios --strict
autocruise lint suites/smoke.yaml --strict
```

Review the [scenario syntax](scenario-spec.md) and [execution policies](execution.md).
Replay on a test device with known data and compare the expected results
and failure cases before enabling the suite in CI.
