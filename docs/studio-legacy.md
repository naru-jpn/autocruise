# Legacy Studio

Use [Workbench](studio.md) at `/` for new scenarios, recording and review.
For existing projects, `autocruise studio` also serves the previous interface
at [/legacy](http://127.0.0.1:7300/legacy). Some controls are in Japanese.
Library demo mode does not load the legacy APIs.

## Moving between interfaces

The project switcher in the legacy UI affects only legacy requests.
Workbench remains bound to the project you started Studio from. Check the
project path and device before running anything. Save pending changes
before switching views and avoid editing the same file in both interfaces.

| Legacy view | What to use it for |
| --- | --- |
| Scenarios | Open a scenario, edit steps and select a device for replay. |
| Runs | Inspect saved observations and step results. Use the arrow keys to move between steps. |
| Heals | Review proposed locator repairs against the original screen before applying them. |
| Flywheel | Review training examples and manage training jobs. Check for sensitive app data before reusing evidence. |

Use Command or Control with S to save and with Z to undo an edit.
Escape dismisses a panel or dialog. Use the stop control to interrupt a
running job. Stopping cannot undo actions already sent to a device.

For shared workflows, keep the reviewed YAML under version control and
[lint and replay it](verification-and-ci.md) after applying a repair.
