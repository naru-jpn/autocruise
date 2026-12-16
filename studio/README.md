# Studio frontend

The Python package serves Workbench at `/` and the previous interface at
`/legacy`. Users can run `autocruise studio` without Node.js. To change the
React frontend, use Node.js 22.12 or newer and npm.

## Run locally

From the repository root, start the Python API in one terminal.

```sh
uv run --extra studio autocruise studio
```

In a second terminal, install the locked dependencies and start Vite.

```sh
cd studio
npm ci
npm run dev
```

Open [the development UI](http://127.0.0.1:5173/). It displays the current
project and run summaries. If the API starts later, select **Retry**.

Vite forwards requests under `/api/` to `127.0.0.1:7300`. If that port is
busy, add `--port 17300` to the Python command and start Vite with
`STUDIO_API_PORT=17300 npm run dev`.

## Verify changes

Run `npm run typecheck` to check types, or `npm run build` to check types
and produce static assets in `studio/dist/`. The build leaves the packaged
Studio assets untouched.

After editing the frontend, run `npm run bundle` in this directory. Include
the generated [Workbench files](../src/autocruise/studio/workbench/) in the
same change. Vite generates the third-party notices from the bundled
dependencies. Do not edit these files by hand.

`npm run bundle:check` rebuilds and compares the files byte for byte. CI also
runs `uv build` from the repository root and tests the wheel in an isolated
environment. Python builds use the checked-in assets and never invoke npm.

## Workbench design system

Open the [component preview](http://127.0.0.1:5173/?design) while Vite is
running. The preview uses local sample data and needs no Python server or
device. It is excluded from production builds.

- Select a step to inspect its properties. Choose **Run sample**, then
  **Output** to see a failed expectation. Select an earlier step to compare.
- Use the appearance menu to select System, Light, or Dark. System follows
  the OS. The browser remembers the choice when local storage is available.
- Use Tab to move between controls, arrow keys to switch tabs, and Escape
  to close menus.

### Contributing a control

Use the semantic variables in [tokens.css](src/styles/tokens.css) for both
themes. Use the UI font for labels and the code font for locators and timing.
Keep selection independent of run status. Selected rows use a flat neutral
background and stronger text. Reserve blue for actions and focus, green for
success, amber for recovery or warnings, and red for failures or destructive
actions. Pair each status with a label or distinct icon.

Start with [the shared controls](src/components/ui/Controls.tsx). Give icon
buttons an accessible label and tab lists a descriptive name. Use the
[preview](src/dev/Preview.tsx) to exercise new states before adding them
to a workspace.

Run `npm test` to check text contrast against the main surfaces in both themes.

## Workbench layout

Use the [Workbench preview](http://127.0.0.1:5173/?workbench) to explore
the layout without a device or backend. Choose **Run sample** to inspect a
recorded failure, then **Open in Workspace** to return to the selected step.
This development-only example never executes a test.

The three buttons beside Appearance toggle the navigator, details and
inspector. Drag a divider or focus it and use the arrow keys. The browser
stores panel sizes and visibility locally. The navigator starts hidden
below 1440 px. Below 1024 px or at heights of 480 px or less, the buttons
switch between single panes. Press the active button again to return to
the editor or run.

The [layout component](src/components/layout/Workbench.tsx) owns pane
visibility. Keep document, session and selection state outside individual
panes so that hiding a pane does not discard work.

## Edit a document

The development UI edits existing project files. Choose a file in Project,
edit the source, and select **Validate** to check a draft in memory. Select
**Save** or press Command-S or Control-S in the editor to write the file.
Drafts live in the open tab. Closing or refreshing the tab discards them.

Studio checks for external changes on focus, on refresh, and before saving.
If the revision changed, **Compare changes** shows the draft beside the
current file. **Keep draft for next save** accepts that revision as the new
base. Review and merge the text before saving again. **Reload from disk**
discards the draft after confirmation. Restart Studio after changing project
directories in the manifest.

## Device inspection

The bearer client lists devices with `GET /api/v1/devices`. Send the selected
serial and resolution (`logical` or `native`) to `POST /api/v1/observations`.
A single rein observation supplies the image and elements. The browser
decodes the image before publishing the pair, keeping intrinsic pixel
dimensions separate from device coordinates. No polling starts on page load.

Only one live read runs at a time. The target interval starts at 500 ms
and increases to one and two seconds on unchanged screens. Freeze retains
the current observation across panel changes. Execution takes priority over
new reads and waits for an outstanding preview for up to ten seconds.
During execution, the Inspector reads the latest numbered snapshot from
`GET /api/v1/sessions/{id}/observations/{number}/screen` on observation
events. A replaced snapshot returns 404. A paused refresh asks the execution
thread for a new observation without dispatching actions.

### Screen coordinates and selection

[Hit testing](src/app/hitTest.ts) maps the rendered image rectangle directly
to device units on each axis. A small aspect ratio tolerance accommodates
pixel rounding. If the orientation or dimensions disagree, picking stays
available in the list. Only reported parent indices define ancestry.
Overlapping frames are ranked by enabled control role, ID uniqueness,
smaller area and then source index. The number in the picker is a one-based
display number within the observation, not a scenario locator.

Selections pin the observation from pointer down. An explicit refresh
replaces that observation and clears its selection. While following a
session, freezing the Inspector neither pauses the runner nor requests an
extra capture. The picker keeps its state in the Workbench so changing
panels preserves the selected snapshot.

## Run a scenario

Select a scenario in **Workspace**. **Run** uses the saved revision. Studio
loads the project policy, handlers and expanded flows at launch. Changing a
file later does not change the running scenario. **Debug** also accepts a
draft and pauses before setup. **Step** runs one authored entry, including
the full contents of an included flow. Both commands can operate a real
device. Use a test device and test account.

**Pause** waits for the current entry, including handlers and recovery. A
final entry can finish the run before there is another pause point. **Resume**
and **Step** discard the cached screen and check for interruptions again.
**Stop** wakes pauses and polling waits. An outstanding device call or model
request may still finish. Studio discards its result before issuing another
action. Leaving the page does not stop execution.

A session groups retries under one ID. A completed run has a separate result
of `passed`, `recovered` or `failed`. Completed ordinary runs appear under
`<runs>/<session-id>/` with a session snapshot, an event journal and a
directory per attempt. Debugging, stepping or recording manual intervention
permanently excludes the entire session from ordinary history. Debug, stopped
and errored sessions keep only event metadata in `.studio-debug/` beside the
runs directory when storage is available. Secret input disables evidence
and journal persistence. Manual device control is not exposed in Workbench.

### Session API

Use the existing bearer client for commands and the event stream. Reloading
fetches recent sessions from `GET /api/v1/sessions`. The server keeps up to
32 sessions and allows eight concurrent workers. The Workbench follows one
active session at a time. Each resolved device is exclusive within this
Studio process, including legacy device routes. Other Studio processes,
the CLI and direct device access are outside that lease.

Stream `GET /api/v1/sessions/{id}/events?after=<seq>` with authenticated
fetch. The last 512 events are replayable. A reset frame carries the current
state if the cursor falls outside that window. Indices are zero-based.
`parent_index` identifies the authored entry and `index` the expanded step.
Events carry observation numbers, never frames or device text. Fetch the
latest frame separately from `observations/{number}` while active. A paused
session accepts `POST observations` for a read-only preview. It does not run
handlers, advance a step or contribute to replay metrics.

## Update the internal API

The generated declarations in [schema.d.ts](src/api/generated/schema.d.ts)
let UI contributors work without a Python environment. For API changes, run
`uv sync --locked --extra dev` at the repository root and then run the following
commands in `studio/`.

```sh
npm ci --prefix tools/api --ignore-scripts
npm run api:generate
npm run api:check
npm run build
```

Include the regenerated declarations with the API change. The generator
uses the repository virtual environment or the interpreter named by
`PYTHON`. Its own lockfile isolates the TypeScript version required by
openapi-typescript. Generation runs in memory and needs no server, project
files, connected devices or credentials.

## Source editing

Each open file has an in-memory `DocumentSession`. Its CodeMirror state owns
text, selection and history. The React view can unmount without losing that
state. Structured callers submit versioned edits in UTF-16 offsets against
the LF-normalized editor document. Use `session.source` for API calls to
preserve the original line endings. The disk revision guards writes and is
independent of the local edit version.

Completion templates are editing aids. Keep them consistent with the Python
scenario schema. Python performs validation and resolves project references.
