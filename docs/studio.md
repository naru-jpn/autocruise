# Studio

Workbench is a local editor and runner for autocruise projects. It ships
with the Python package. You can edit scenarios and inspect run summaries
without a device, Node.js or a separate web server.

To try Studio without a phone, run `autocruise demo` and follow the
[Library walkthrough](quickstart.md). The simulated device is labeled
**Library · Demo**. **Reset** restores the bookshelf without changing files.

## Open a project

[Install autocruise with Studio](../README.md#installation), then start Studio
in the directory containing your project's `autocruise.toml`.

```sh
cd /path/to/my-project
autocruise studio
```

Open [Workbench](http://127.0.0.1:7300/). If the port is busy,
pass `--port 17300` and use that port in your browser. Studio accepts local
connections only. Run it on a trusted machine.

## Workspace

Select a scenario, flow, handler, suite or project manifest in **Project**.
On narrower screens, use the project toggle to reveal the file list.

### Record a scenario

1. Open a scenario or choose **+** in Project and create a **Scenario** draft.
2. Select an unlocked test device. Wait for **Live**, choose **Control**,
   then choose **Record** in Inspector to append. To insert, choose
   **Record after** from a row menu. Earlier steps are not replayed.
   Check the device name and wait for **Recording** before tapping.
3. Tap or drag in the preview. Wheel strokes and drags become
   [swipes](scenario-spec.md). Direct interaction on the phone is not recorded.
   To add an assertion, choose **Inspect**, freeze the screen, pick an element
   and add **Expect**. Resume live video and choose **Control** to continue.
4. Choose **Stop** to return to Inspect. If an action needs review, Studio
   opens it in **Properties**. Select a **Needs review** row to return to it.
   Choose a target, enter an ID, explicitly accept device coordinates or discard
   the action. A lost response needs manual verification on the device.
5. Resolve all remaining actions, review Steps or Source, and **Save**.
   Undo and Redo affect the draft only. Neither sends an input to the device.

Studio looks for an observation captured before the gesture and checks
that it resembles the displayed frame. A missing observation, overlapping
controls or an uncertain replay point can require review. A popup can
still intercept an input. Add explicit expectations to check the result.
During recording and while review is outstanding, Source shows only
materialized steps and is read-only. Save and execution remain unavailable.

Recovery copies contain scenario text and unresolved positions. Treat them
as sensitive. Use secret references and a trusted local account. Copies are
stored outside the project under `autocruise/studio/drafts` in the user's
application support directory on macOS, local app data on Windows or XDG
state directory on Linux. Saving a clean draft or discarding the recovery
copy removes the checkpoint. To recover after a restart, open the scenario
and choose **Restore draft**. No input is replayed. If the disk revision
changed, compare the recovered source before deciding what to keep.

Up to 24 pending screenshots per document are held in memory. Screenshots,
audio, raw element trees and control credentials are excluded from recovery
copies. Target suggestions and screenshots may no longer be available after
Undo or a reload.

### Edit steps

Scenarios, flows and handlers open in **Steps** when Studio can read their
step list. A single click selects a row. Double-click it, press Enter on
the focused row, or choose its pencil to open **Properties**. Select another
step to update the open panel. Press Enter in a field to apply a change
or Escape to cancel it.

Drag the divider to resize the panel. Collapse it with the down arrow or
press Escape on a focused row. The panel remembers its height. On smaller
screens, use **Details** to switch between the editor and the panel.
Choose **Show source** to jump to
that step in the file. Both views share one draft and undo history.

**Add step** appends to the list by default. To insert several actions
between two existing steps, choose **Insert after** from the first row's
menu. The insertion point advances with each addition. Selecting another
row leaves it in place. Reset the insertion point to append again.

With a step focused, use these shortcuts. Use Ctrl in place of Cmd
outside macOS.

| Action | Shortcut |
| --- | --- |
| Select a range | Shift + Up or Down |
| Toggle individual rows | Cmd + click |
| Move the selection | Alt + Up or Down, or drag the grip |
| Edit intent | F2 |
| Add at the insertion point | / |
| Insert after the focused step | Shift + Enter |
| Duplicate | Cmd + D |
| Copy, cut or paste a list of steps | Cmd + C, X or V |
| Delete selected steps | Backspace or Delete |
| Undo or redo | Cmd + Z or Cmd + Shift + Z |

Studio validates the proposed draft before applying a paste. If validation
fails, the draft stays unchanged. Use **Source** for YAML anchors, block
scalars or edits that would discard comments.

### Configure a scenario

Click the title above the outline to edit document **Properties**. Set
the app and platform, expand **Setup** to relaunch or open a URL, or add
public values under **Variables**. Reference a variable as `${account}`.
Choose **Secret** when adding a Type step for a password. Enter only the
environment variable name. A secret anywhere in the expanded scenario
suppresses evidence for the whole run and requires recovery, AI checks
and triage to be off.

### Reuse a flow

Choose **+** in Project, select **Flow** and enter a name such as
`auth/sign_in`. The draft stays in the browser until you save it. Add
steps and declare **Inputs** in the flow's document properties. Save the
flow, then choose **Add step → Flow** in a scenario and supply the inputs.
Only declared inputs are in scope inside a flow.

Expand the arrow on a Flow row for a read-only preview. Select a nested
call to expand it or open the definition to edit shared behavior. A draft
preview can differ from the saved definition used during execution.

### Combine expectations

Select an Expect row and choose **All** or **Any** under **Match**.
Expand individual conditions to edit, reorder or remove them. **For**
requires successive matches over a duration such as `2s`. **Timeout**
limits the total wait. All children see the same observation.

### Handle an interruption

Create a **Handler** from Project or select a locator in Inspector and
choose **Use as condition → Create handler…**. Set **When** to identify
the interruption. Under **Then**, choose **Handle and continue** and
add steps to clear the trigger, or choose **Fail the scenario** and enter
a message. A handler can respond when the runner observes the dialog.
It cannot interrupt a device request already in progress.

Save the handler, then choose **Handlers** in the scenario properties.
**Inherit** leaves the list unspecified. A suite or profile can override
the displayed project defaults. **Custom** replaces the inherited list
in the order shown. The first matching handler runs. **Disabled** writes
an empty list. Creating a file alone never enables it.

With an Expect selected or a handler open, **Use as condition** also
lets you append a visible check to the expectation or trigger. A single
condition becomes an **All** group. Existing groups keep their operator.
See [Writing scenarios](scenario-spec.md) for examples and limits.

### Edit source

**Source** highlights YAML, JSON and TOML. Press Ctrl+Space for suggestions.
In a YAML scenario, type `- ta` under `steps` and choose `tap` to insert a
step template. Replace the selected placeholder with your own ID. Use
Cmd+F or Ctrl+F to find text and Escape to close search. Press Escape
then Tab to move focus outside the editor.

Switch files freely. Each file has its own undo history, cursor position
and draft. A dot marks unsaved files. Drafts live in this browser tab's
memory and disappear if you close or reload it.

### Find and fix problems

Studio checks the active draft after a short pause. Choose **Validate**
for an immediate check. **Problems → Current** includes issues in referenced
definitions. Select a problem to open the affected field or source range.
Use the **From** links to return to a caller. In the editor, F8 and Shift+F8
move between problems in Source.

**Project** shows known results. Choose **Validate project** to check the
files in the project tree, including open drafts. Each file is checked
against saved versions of its dependencies, just as in a debug session.
Save a changed flow or handler before checking its callers. Project checks
do not contact a device or an AI provider.

Filter by severity to separate errors from warnings and information.
Information does not count towards the problem total. Suggested variable
corrections change only the affected field in the active draft. You can
undo them. For missing flow inputs, select **Enter** to supply the value.

### Save work in progress

Choose **Save** or press Cmd+S on macOS or Ctrl+S elsewhere to write the
active file. Saving preserves undo history. If validation fails, choose
**Review problems** or **Save anyway**. The latter writes the current
draft with its errors. Editing it again requires a new validation. The
project manifest always requires a valid configuration. Errors block
execution, while warnings alone do not. Run and Debug also check the
execution settings and required secrets before opening a device session.

If another editor changed the
file, **Compare changes** shows the disk version alongside your draft.
**Reload from disk** discards the draft. **Keep draft for next save**
retains your edits and accepts the displayed disk version as the new
baseline. The next save replaces that version. If Studio cannot read the
file, **Download draft** lets you keep a separate copy.

Restart Studio to switch projects or apply directory changes.

## Verify device playback

Studio uses the configured project audio source when present. To allow
native playback for scenarios with audio checks and no configured source,
start Studio with the following option.

```sh
autocruise studio --device-playback
```

For Android 13+ playback, use the server installed by
[`autocruise setup --device`](tools.md#device-automation) or pass a verified
server with `--scrcpy-server`. See the [USB prerequisites](capture.md).
Installing the server alone enables no audio.
Native capture requires a local rein endpoint and a verified USB target.
The `ios:<filter>` form additionally checks the matching iOS name or ID.
The playback option controls audio verification independently of Inspector video.

Without a usable route, Studio cannot run an audio check. A missing route
is reported before connecting. Failed device preparation prevents the first
action. Secret scenarios skip unused audio and reject requests to save
clips. Use an isolated test device because playback can include other apps.

## Inspect a device

After [device setup](tools.md#device-automation), unlock your device and open **Inspector** in Workspace.
Use **Choose device** in the header or **Find devices** in Inspector.
Studio shows the model, device name, OS version and USB connection when
available. Matching models include the last six characters of the device ID.
The header keeps the selected target visible as you edit.
**Inspect** is read-only and selected by default. Selecting a device also targets the next Run,
Debug or Step at that device.

**Live** starts automatically on supported physical devices. Video
requires H.264 decoding via WebCodecs and the [USB prerequisites](capture.md).
With multiple USB iPhones, give each a distinct device name. Studio uses the
selected serial to identify the phone and its exact name to find its video input.
When Live starts automatically on iOS, Studio prepares the USB video input
before contacting the automation agent. The first connection can take longer
while Xcode rediscovers the phone. Studio keeps device discovery available
until shutdown. Stopping the last standalone viewer releases its video input.
For Android, run `autocruise setup --device` once and restart Studio.
To use a separate copy, pass `--scrcpy-server /path/to/scrcpy-server-v4.0`.
If Studio falls back to snapshots, check `autocruise doctor` and confirm
that `adb devices -l` lists your authorized USB device.
No audio is sent to the browser. If the device or decoder is unavailable,
Inspector continues with periodic snapshots. **Stop live** returns to
snapshots. Choose **Start live** to resume video. Reconnecting an iPhone shortly after
disconnecting may take several seconds while macOS rediscovers the device.
If the connection drops, unlock the device, check USB and choose **Reconnect**
or select a device again. Studio never repeats an input or restores Control
on reconnection. For iOS, set the project app ID in `autocruise.toml` so
Inspector can read its elements even when you opened the app manually.
Inspection never activates a background app.

In **Inspect** with Live video, click the image or use **Freeze screen** to request a new
snapshot and its matching element tree. The device keeps running. Check the
new image and click the intended element there. Coordinates from a moving
frame are never used for picking. In Snapshot mode, Freeze holds the
displayed observation. **Refresh screen** replaces the frozen observation.
**Resume live** returns to the previous viewing mode.

With a compatible rein host, Refresh and freezing live video request the
hierarchy used to build that snapshot. Automatic snapshots stay compact.
The picker shows direct parents only when both entries are present. On
Android, **Drawing order** compares siblings under the same parent and
**Window layer** describes a window on its display. Neither identifies
which control will receive a tap. These fields stay out of scenario locators.

On devices advertising `freshTree`, a detailed read requires confirmation
of an accessibility cache reset. This cannot prevent changes between the
tree read, screenshot and input. Other devices can still supply a hierarchy
without a reset. Older hosts may provide only the compact list.

Switching to Runs or hiding Inspector suspends updates. Backgrounding the
browser tab clears the device selection and frozen view. Select the device
again when returning. Standalone previews stay in memory.

During execution, Inspector follows the runner's observations. **Start
live** can attach to video prepared for that execution. In a paused session,
use Refresh to inspect without advancing the scenario. Secret input disables
previews. After execution, select a device again to resume inspection.

### Pick an element

Hover over a control to see its bounds, role and name. Click to freeze the
displayed observation and open **Element**. This sends no tap to the device.
A clear hit opens the control directly. When more than one control could
receive the tap, or another view could intercept it, choose a candidate
before inspecting locators. A single candidate can still need confirmation.
Visual order can put a candidate first without proving it receives input.
You can inspect a text label or disabled control even when nothing is tappable.

On iOS, a button can report the bounds of its entire list row while
accepting taps only near the caption. The picker warns when a button and
its enclosing cell share bounds. Verify the tap location before relying
on a center tap. A unique locator alone cannot establish the hit area.

Picking uses the frozen observation without reading the device again.
If the snapshot is no longer available for point selection, use **Elements**
on the frozen screen or refresh and pick again. The breadcrumb shows only
parents reported by the device. Frame values are the left and top coordinates
followed by width and height, in device units.

Use **Elements** to search by text, ID, role, type or selector. This also
works for elements with no visible frame. Move through matches with the
arrow keys and press Enter to select. Drag the divider to resize details.
With the picker focused, use the up and down arrows to cycle through
overlapping elements. Escape releases the selection and follows the latest
screen again. Freezing the view during a run leaves execution running.

If a menu or dialog appears on the device after you select an element,
the frozen image and locators still describe the earlier screen. Use
**Refresh screen** to clear the selection and inspect the new overlay.
The element list stays open if you were searching it.

Use **+** or **−** to zoom around the selected element. Scroll to pan,
click the percentage for 100%, or press **0** to fit. Zooming uses the
existing image. For sharper detail outside a run, use the image button to
capture a new full-resolution screen and freeze it. This replaces the image
and elements together and clears the previous selection.

### Control a device

With an unlocked USB device selected, wait for **Live** and choose **Control**.
If you froze a snapshot, resume the preview first. Wait for **Controlling**
and check the device name. Clicks now
operate the real device, including dialogs and system controls.

- Click inside the image to tap that exact position. The ring marks your
  input. Watch the live image to check the result.
- Drag to swipe horizontally, vertically or diagonally. The line previews
  the stroke. The device starts moving when you release. A prolonged
  stationary press, a drag out of bounds or a canceled gesture sends nothing.
- Scroll with the pointer over the intended region. Studio groups wheel
  and trackpad events into short swipes. The device controls momentum.
  Pinch zoom and long press are unsupported.

Press **Esc** or choose **Inspect** to stop controlling without stopping
the video. Freeze the screen to pick an element and add a draft step.
Gestures add steps only while **Record** is active. Resume live video
and explicitly choose **Control** to continue.

Only one tab per device can control it in this Studio server. Wait for
the response and a newer video frame before tapping again. Extra taps
and drags are discarded. Freezing, stopping video, switching devices,
losing the stream or starting execution ends control. Debug pauses remain
read-only. A command already sent may finish after leaving Control.

If the video stalls, check the device and restart live video if necessary.
If the input outcome is unknown, check the actual phone before enabling
Control again. When prompted, confirm that check in the device panel.
A lost driver response blocks further execution on that device until
reviewed. Studio never resends the gesture automatically. A popup may
still appear after the displayed frame and receive the input.

### Add a step from a device

Open a scenario, flow or handler in **Steps** and select an element in
Inspector. Under the locator you want to use, choose **Tap**, **Expect**
or **Type**. Expand **Other locators** to use an alternative. If the
element is disabled or the locator matches several elements, only
**Expect** is available.

Review the file, insertion position and locator. For **Expect**, choose
whether the element should be visible or hidden. For **Type**, supply a
value or reference. Choose **Add step** to update the draft. The next
insertion follows the new step. Undo works across Steps and Source.

Adding a step leaves the device untouched and the screen frozen. Use
**Resume live** to follow changes on the device. During a run, Inspector
supports inspection and copying only.

### Copy a locator

Select an element and check **Recommended**. The match count refers to the
frozen screen. Move the pointer over a locator or focus its copy button to
highlight the matches that have visible frames. Expand **Other locators**
to compare alternatives.

Use the copy button to copy a YAML fragment such as `{ id: continue_button }`.
With the picker focused, press **⌘ C** or **Ctrl C** to copy the recommendation.
Selecting text preserves normal copying. Paste the fragment after `tap:`,
`into:` or `visible:` in a [scenario](scenario-spec.md).

Tap and Type need exactly one enabled match. A presence check can match
several elements. When only position distinguishes matches, the picker shows
the position starting at one and copies a zero-based `index`. Reordering
the screen can change what it selects. Role-only and position-based locators
never become recommendations. Studio also skips driver selectors that
distinguish siblings by position, including the first unnumbered sibling.
An ID can match the displayed text. Check whether it changes with the
language of the app before relying on it across locales.

Studio checks the frozen element list locally using the runner's matching
rules. It does not capture a second screen. Check the YAML before sharing
it, as displayed labels may contain personal information.

## Choose a tap position

Leave **Position** at **Default** for ordinary buttons. To reuse a point
from a frozen screen, select the control, choose **Tap** under its locator
and choose **Use picked position**. A selection from the element list has
no picked point. Adding a draft sends no input to the device.

In **Properties**, select **Custom** to edit X and Y as percentages from
0 up to (but excluding) 100. The crosshair shows the position within the
full element. For example, 10% and 50% become
[`at: { x: 0.1, y: 0.5 }`](scenario-spec.md#tap-position) in Source.
A crosshair marks custom positions in the outline. Choose **Reset to
default** to remove the position and keep the locator.

## Run and debug

Managed rein starts on demand. If you run your own server, start it before connecting. Studio uses
the [project AI settings](ai-providers.md). Install the `all` extra if your
provider requires the OpenAI SDK.

- **Run** executes the saved revision. **Debug** can use an unsaved draft
  and pauses before setup. **Step** executes one authored step, including
  any flow it calls. These controls can operate the connected device.
- **Pause** takes effect between authored steps. **Resume** checks the
  current screen again. **Stop** interrupts waits and prevents further
  actions after a pending device or provider call returns.
- Reloading the page reconnects to the running session. Closing the tab
  leaves the session running. Stop it before shutting down Studio.

The outline marks each step as it runs. A check means it passed, a
warning means it recovered and a cross marks a failure. At a pause, Studio
selects the last completed step and shows how many steps have finished.
For example, after two steps, selecting step 1 lets you review it. Clicking
**Step** still executes step 3. Selecting a row never sends device input.

Compare **Before** and **After** in the right pane. A circle on **Before**
marks a known tap target. **After** shows the first available observation
after an action or the observation used to check an expectation. The app
may still be loading. Use an explicit expectation to verify a result.
A failure shows the last available observation. **Return to current**
follows execution again. Choose **Inspect current** while paused to
refresh the device screen, or **Back to Inspector** after execution.

Run reuses existing observations. A final action may have no later image.
Step can request one more observation after the final action. Workspace
keeps up to 48 images (8 MiB per attempt) in memory. Starting another
session clears completed previews. On physical devices the server also
clears them five minutes after completion. Stop and errors discard them.
An image already displayed in a tab can stay visible until you leave it.

**Runs** lists saved attempts and their trace images. Choose a trace row
to compare its image with the following observation, when available.
**Open in Workspace** selects the matching source step if Studio recorded
the source and the file still matches. Debug sessions, stopped sessions
and infrastructure errors stay out of ordinary run history.
Scenarios with secret input suppress evidence and require recovery and
AI checks to be off.

### Compare Studio and CLI results

Save the scenario and return the test app to the same starting screen before
each run. To include a CLI attempt in **Runs**, point `--trace-dir` at the
project's runs directory. For a project created by `autocruise init`, run this from the project
root with your scenario path and device serial.

```sh
autocruise run scenarios/search.yaml --serial "$SERIAL" --trace-dir .autocruise/runs --json
```

Refresh **Runs**, select the attempt and open **Stop reason**. For a failed
expectation, check `failure.source_file` and `failure.source_step` in the
attempt's `meta.json`. Find the corresponding step in `trace.jsonl` and open
its `image` relative to that attempt's directory to see what the device
showed. Keep these files private. They can contain screen text and images.

The [legacy interface](studio-legacy.md) remains at
[/legacy](http://127.0.0.1:7300/legacy) during migration for device picking,
repair review and training. Switching projects there leaves Workbench bound
to its original project.
