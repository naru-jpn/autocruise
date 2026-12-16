# Evidence and logs

Start with the [run result](cli.md#output-and-ci). Use the trace when you
need to see what the app showed, which target matched, or what changed
before a failure.

## Capture a run

From a [Library project](quickstart.md), choose an empty evidence directory
so this example selects exactly one attempt.

```sh
autocruise run scenarios/01-save.yaml --trace-dir evidence
autocruise compile evidence/*/trace.jsonl -o scenarios/draft.yaml
```

The second command creates a draft. [Review its expectations](exploration.md)
before adding it to a suite. Replaying a trace with `autocruise replay`
executes actions again. For read-only investigation, inspect the files or
open [Studio](studio.md).

Device runs from the CLI can opt into trace storage with `--trace-dir`.
Exploration records a trace for compilation. Library uses
`.autocruise/runs` by default. To see CLI evidence in Studio, choose the
project's configured runs directory.

## Read the files

A run directory contains the following files when evidence is available.

| Path | Contents |
| --- | --- |
| `meta.json` | Run result and metadata for the attempt |
| `trace.jsonl` | One JSON record per recorded step |
| `frames/NNNN.jpg` | Screen image associated with a trace step |
| `audio/NNNN.wav` | Optional retained audio clip |

Studio also stores session information in `session.json` and
`events.jsonl` under the session ID. Use the attempt's run ID to locate
the corresponding trace. Retries can produce multiple attempts.

Start with the failure's `source_file` and `source_step` to find the YAML.
Use the trace step number to find a frame. These numbers can differ when
a flow expands into several actions. Compare observations around the
failure and check recovery events before changing a locator.

## Inspect audio

For [audio checks](capture.md), select a source such as
`--audio-source ios` or `--audio-source file:clip.wav`. Inspect measured
levels (`rms_db`, `peak_db`), duration, silence and clipping ratios,
channel count and sample rate. Levels alone cannot identify spoken words
or prove which app produced a sound.

The default `--audio-save-clips on_fail` retains available clips for
failure analysis. Choose `always` for a focused investigation or `never`
to omit clips. When a clip is saved, `clip_path` is relative to the run
directory. A missing clip does not imply silence.

## Protect app data

Screenshots, element text, logs and audio can contain private information.
Use test accounts, limit retention and inspect artifacts before sharing.
Scenarios with secret input suppress run evidence. Keep other sensitive
data out of scenario text, filenames and command arguments. Review the
[provider policy](ai-providers.md) before allowing remote processing.
