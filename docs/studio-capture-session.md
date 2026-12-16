# Studio capture sessions and live preview

[Inspector](studio.md#inspect-a-device) offers opt-in live playback.
The [HTTP routes](../src/autocruise/studio/api/previews.py) bind browser
selections to the coordinator. The [decoder](../studio/src/api/video.ts)
plays video in memory. Snapshots remain the default for picking elements. See [the capture contract](capture.md) for provider behavior.

The [coordinator](../src/autocruise/studio/services/capture.py) exposes
internal selection, validation, subscription and disconnect operations.
A grant belongs to one selection. Disposing its reader permits a brief
iOS reuse period. Disconnect revokes that grant immediately. Reserving a
device for execution invalidates all standalone grants for the serial.
The coordinator does not issue browser credentials or expose media routes.
Both replay entry points use the same admission authority. The standalone
CLI retains its own audio lifecycle.

## Decisions for the first release

Selecting a device in a visible Inspector requests a read-only preview.
Opening a document, opening the device list and starting Studio do not
start capture. The Editor borrows a frozen observation to author a step.
Only the execution worker drives a running scenario. Starting, pausing,
stepping and stopping keep their existing meaning.

A user switching from editing to debugging should see the same phone,
without choosing a capture mode. Keep the existing preview during handoff
when safe. A run started without an active preview can use its own
observations throughout. Opening Inspector halfway through playback must
never restart USB capture.

| User action | Display | Effect on the device |
| --- | --- | --- |
| Select a device | Connecting, then Live or Snapshot | Verify the exact device. Start video only if eligible. |
| Enable Control | Live with explicit input status | Issue a separate input capability for that reader. |
| Change documents | Keep the current preview | No new session. A draft does not own a phone. |
| Freeze or pick | Show one fresh, matched screenshot and element tree | Take one authorized observation. Never send a gesture. |
| Add a step | Keep the selection frozen | Edit the document only. |
| Resume live | Clear selection and follow new frames | Subscribe again if necessary. |
| Start Run, Debug or Step | Clear the old selection. Follow the run. | Reserve the resolved target, prepare and check readiness before acting. |
| Pause | Follow live motion when available. Label the last run observation separately. | Keep execution ownership. Refresh uses the paused worker. |
| Hide Inspector, change to Runs or background the tab | Stop delivery to this viewer | Other viewers and execution audio continue. |
| Reload or close a tab | Release that viewer | A run continues. Reload may follow the same active run after authorization. |
| Finish or stop | Clear all preview state. Show the result. | Release run resources. Require a fresh device selection for authoring. |
| Disconnect Inspector | Clear this tab's target and pinned content | Release its interest immediately. Never stop someone else's run. |

## Ownership

Use one application-scoped `CaptureCoordinator` shared with the existing
`DeviceLeases`, Inspector, Sessions and legacy entry points. Keep it in
Studio services. The provider package has no knowledge of tabs, projects
or execution policy. No global current device and no per-document servers.

```mermaid
flowchart TD
    Workspace["Workbench tab"] -->|preview request| Coordinator["CaptureCoordinator"]
    Editor["Scenario Editor"] -->|frozen observation| Inspector
    Inspector -->|one read| Leases["DeviceLeases"]
    Execution["Execution worker"] -->|exclusive control| Leases
    Execution -->|prepare and borrow audio| Coordinator
    Coordinator -->|admission and handoff| Leases
    Coordinator -->|one scope per resolved device| Capture["CaptureSession"]
    Capture --> Video["VideoStream per viewer"]
    Capture --> Audio["AudioStream for execution"]
    Video -->|H.264| Workspace
    Audio -->|borrowed source| Rein["ReinClient"]
    Inspector --> Rein
    Execution --> Rein
```

- **Control.** Extend the existing lease authority. Keep one control owner
  per resolved serial across Studio routes. Inspector reads are short
  leases. A long-lived video subscription never holds a preview read
  lease. A second execution on the same target receives `device_busy`.
  The UI follows one active execution at a time. Different physical devices
  can proceed independently. This coordination is local to one Studio
  process. It cannot exclude another CLI process.
- **Acquisition.** The coordinator owns at most one prepared capture
  scope per physical device. Bind it to the resolved rein endpoint,
  platform, exact serial and connection generation. Use the serial as a
  conservative exclusion key, including across aliases. Never reuse a
  local USB source for an unverified remote endpoint or simulator.
  A replaced transport requires a new resolution and generation.
- **Delivery.** A tab owns a cancellable request and a decoder. Execution
  owns a separate interest lasting until the worker finishes, including
  pauses. It borrows one private audio reader when needed. The coordinator
  owns teardown. Releasing a viewer cannot terminate execution.
- **Selection.** Keep the authoring target in Workbench, independent of
  document changes. During execution bind the view to the execution ID
  and its resolved target. Never retarget an active run by changing a tab.
  Other tabs lose standalone access on that device and must explicitly
  follow an authorized run. Legacy executions revoke standalone previews
  and offer no live handoff in the first release.

A control reservation, media scope and viewer have different lifetimes.
Use existing execution states. Track media as absent, preparing, ready,
closing or failed. Frozen and hidden are local view states. Do not add
them to the execution state machine.

## Admission and handoff

One serialized transition per serial coordinates reservation, preparation,
replacement and release. In the short admission critical section, mark the
pending owner, invalidate previous grants and increment the epoch. Release
the lock before calling rein, compiling a helper, opening a provider,
joining a worker or awaiting client IO. Recheck the owner and epoch before
publishing a result. Close a late result and wait for previous teardown
before preparing a replacement. A slow device must not stall other serials.

1. Validate the document, profile, secret policy and requested audio
   route. Resolve the exact device using read-only rein calls. Fail on
   ambiguity, mismatched platform or changed identity.
2. Reserve execution before draining outstanding Inspector reads. Reject
   new standalone reads and streams for the serial. Revoke all old viewer
   grants, clear queued frames and notify tabs to clear pins and canvases.
   Keep the underlying compatible scope available for handoff. Never wait
   for a browser acknowledgement to revoke server access.
3. Determine required audio and optional video. Reuse a compatible scope
   only when its identity, policy and plan agree. Otherwise close it,
   prepare once and revalidate rein readiness before the first action.
   If teardown or draining fails, do not act. Clear the reservation through
   cleanup and keep an uncertain device unavailable until revalidated.
4. Open a new private audio subscription when required. Wait for actual
   samples. Give the worker a borrowed source. Attach eligible viewers
   under the execution epoch. Video startup may degrade to observations.
   Required audio failure stops preparation. Do not let an optional
   preview silently change the meaning of an assertion.
5. On stop, cancellation, exception or completion, revoke delivery, detach
   readers, close the scope and release control last. Keep a cancelled
   preparation reserved until its in-flight work has unwound. Do not
   restore old preview grants. On Studio shutdown reject new requests,
   stop sessions and drain all remaining scopes.

### Revocation across tabs

A selection grant is scoped to a workspace, resolved target, owner epoch
and authorized purpose. Return it from an authenticated selection request.
Keep it in tab memory. Require the same grant for standalone observations,
including fallback refreshes. Never issue a new one from an automatic
retry. Session observations remain bound to the session and observation
number. Reject requests at admission and check the epoch again before
delivery. An old request that finishes after revocation cannot publish.

Keep a lightweight status subscription while a selection or frozen view
is displayed, including when video is unavailable. On revocation or
status loss, blank the display and clear the pin, element tree, locator
suggestions and pending picks. A suspended tab must hide old content before
backgrounding and validate its grant before showing anything on return.
A server cannot erase pixels already delivered. The hard guarantee is
that it stops new delivery before protected actions begin. Never include
media in status events.

### Integration changes

Before 6a, [Runner.connect](../src/autocruise/execution/runner.py) opened the
configured audio source before resolving a device. Both the
[execution worker](../src/autocruise/studio/services/sessions.py) and a
[legacy route](../src/autocruise/studio/routes_scenarios.py) now supply a scoped
binding. It runs after device resolution and before opening media.
Rein borrows audio only within the binding. The lease spans source
teardown, including for external sources. A read-only identity check after
native configuration prevents dispatch on an unexpected target.

### Capture plan

| Situation at admission | Policy |
| --- | --- |
| Standalone Inspector | Video only. No implicit audio. |
| Ordinary run without an active preview | No video. Use execution observations. |
| Ordinary run with an eligible visible preview | Prepare video before playback. Retain a compatible scope. |
| Native audio verification | Declare audio before playback. Combine with video only when eligible. |
| Explicit external audio source | Keep its configured semantics. Do not also open native audio. |
| Evidence suppressed | Revoke every viewer before any action. No preview, screenshot delivery, frame cache or recording. |

Use the resolved scenario, including nested checks and flows, and the
explicit project audio setting. No inferred permission to start a
microphone. Preserve configured file and host sources. Map plain `ios`
to verified device playback in Studio. Treat filtered `ios:<selector>`
as an identity constraint. Reject unresolved or conflicting filters before
opening media. Offer Android playback through an explicit device playback
choice. Do not reinterpret an existing FFmpeg input string. A required
check with no valid route is a preflight error. For a sensitive execution,
allow only explicitly required, policy-permitted in-memory verification.
Reject incompatible clip or recording requests. Never forward PCM to a tab.

On iOS, a change to the output set can interrupt playback. Replan only
before acting. If preview was absent at preparation, keep using execution
observations even when Inspector opens later. Apply this rule consistently
to Android for the first release. Android still starts and stops its
planned producers independently. On iOS an execution may retain planned
native outputs with delivery gated. Make this visible to the user.
An explicit withdrawal of capture permission ends acquisition and stops
any execution that depends on it.

Outside execution, stop forwarding immediately on hide. Allow a proposed
five-second grace period for an idle iOS video scope during navigation.
Cancel the timer on renewed demand. It is a reuse window, not a discovery
guarantee. Explicit disconnect, device switch, policy revocation, project
change and shutdown bypass the timer for an unowned scope. A different
active viewer keeps its own eligible interest. Closing the last Android
reader stops that producer immediately.

## Media and observation paths

A comparison with WebSocket
supports using streaming HTTP for the initial one-way preview. The benchmark
is separate from the production API. All 32 Pixel 4 follow-up gestures reached
the canvas. The earlier source stall remains unexplained. During device
validation, check source, arrival and draw counts after confirmed motion.
Idle screens can legitimately produce no frames.

Keep JSON requests for commands and the execution event stream
for progress. Use identical encoded input, decoder settings, device actions
and browser conditions. Alternate the order of trials. Compare time to
first paint, input-to-visible-change latency, CPU, RSS, accumulated lag,
cancellation and repeated reconnects. Report median and tail latency,
including the number of trials. Test a slow viewer alongside a healthy
one. Include authentication and cleanup complexity in the decision.

### HTTP preview v1

All routes below are authenticated POSTs under `/api/v1`. Use the Workbench
bearer and send selection data in JSON bodies. The loopback and origin
checks run in ASGI middleware so write deadlines cover the transport send.

- `/selections` accepts a kind (`device` or `execution`) and target (exact
  serial or session ID). It returns an opaque grant held in tab memory.
  Each grant admits one stream. Standalone `/observations` also requires
  this grant and the same serial. Executions retain numbered observations.
- `/selections/status` renews a 15-second lease. The tab checks every two
  seconds with a four-second timeout, including while frozen. Selection
  loss clears the viewer. `/selections/release` revokes only that selection.
- `/previews` accepts the grant and returns an uncached
  `application/vnd.autocruise.preview.v1` response. Admission failures
  use the standard JSON error envelope. Disconnect or a two-second write
  timeout releases the reader. Device handoff drains in-flight writes.

Each record starts with a big-endian unsigned 32-bit byte count excluding
the length itself, limited to 8 MiB plus 33 bytes. The first byte of the
counted body is the type. Multi-byte fields use network byte order.

| Type | Payload after type |
| --- | --- |
| 0 | Epoch (u64), reader UUID (16 bytes), width and height (u32 each), Annex B SPS/PPS |
| 1 or 2 | Signed presentation time (i64 microseconds), Annex B key or delta access unit |
| 3 | Empty heartbeat after one second without video |
| 4 | One byte, 1 for source termination or 2 for expired access |

The browser parses partial and coalesced records. It keeps only the latest
decoded frame, closes discarded frames and waits for a keyframe after
decoder queue overflow. A stalled connection or unavailable decoder returns
to observations. Expired access requires a new selection. Static screens can
produce heartbeats alone. A late subscriber waiting for its first frame can
use snapshots without restarting a shared producer.

A video frame supplies motion feedback. Element selection requires the
screenshot and tree from the same rein observation. On Freeze or Pick,
stop accepting old frames, acquire the observation and show it before
committing a selection. When content has shifted, let the user choose
again. Never silently map an old pointer to a new screen. Rotation or
a configuration change invalidates coordinate mappings and pending picks.
Use rein logical dimensions and the actual rendered content rectangle.

### Manual control admission

The authenticated [control routes](../src/autocruise/studio/api/controls.py)
share the execution admission lock. A standalone selection and a recent
displayed frame are required for `POST /controls`. Only the returned
control capability can submit `POST /controls/input`. Each command
includes a strictly increasing sequence, a frame reference and a single
gesture. `POST /controls/release` retires the capability. Neither the
selection ticket nor a serial alone authorizes input.

Both ends count video packets, including skipped packets, separately from
configuration records and heartbeats. The live decoder carries that ordinal
through WebCodecs to the canvas draw. The original wire PTS stays intact.
The server checks the reader UUID, configuration, dimensions, ownership
epoch, expiry and a bounded arrival-time history. The initial freshness
limit is 1.5 seconds from host packet receipt. This measures neither time
on the device nor complete display latency. An idle encoder can also
trigger the limit. A heartbeat cannot make an old frame current.

The browser fits the image inside the canvas and excludes letterboxing.
The server converts fractions to logical coordinates, checks rounded
bounds and sends one existing rein tap or swipe. The input path performs
no element or screenshot lookup. The `X-Control-Through` response header
identifies the packet count at admission. The next gesture needs a newer
draw and the server checks packet arrival against the preceding dispatch.
Neither acknowledgement nor a new frame proves the intended UI result.

Admission marks the serial busy before driver I/O and releases the lock
during I/O. Run revokes the preview and waits for admitted input to drain.
An unknown driver outcome blocks execution until explicit review in a
new control request. This state is local to a Studio process. Independent
CLI processes and actions directly on the phone remain outside this lock.

During a run use only worker observations. A paused Refresh stays on the
worker thread. Never poll rein in parallel. Resume requires a fresh
observation. Manual intervention remains out of scope. A future intervention
must pass through the paused worker and mark the session as intervened
before dispatch. A preview, freeze or document edit is never an intervention.

## Failure boundaries

| Signal | Response |
| --- | --- |
| No video packets, heartbeats healthy | Keep the last frame with its age. Allow a fresh observation when authorized. |
| Viewer lost or decoder failed | Release only that reader. Use an authorized snapshot or offer Retry. |
| Android video producer ended | Release ended readers. Reopen planned video on demand after identity validation. Preserve audio. |
| Shared iOS helper exited | End both channels. If audio is required, stop verification. Otherwise follow worker observations until a safe boundary. |
| Audio is stale, lost or discontinuous | Invalidate the affected window. Require fresh contiguous samples. Fail an unmet verification as unavailable, never as silence. |
| USB loss or changed identity | Invalidate the entire generation. Stop dispatch. Re-resolve explicitly before a new scope. Never replay an uncertain action. |
| Sensitive run or revoked access | Clear all tabs' preview delivery, queued work and selection. Reject fallback reads. Require a new explicit selection after release. |

Use host monotonic arrival times for freshness. A provider timestamp is
relative to its own clock. A silent PCM buffer alone cannot prove muting.
Do not treat the observed iOS rediscovery interval as a required sleep.

## Delivery and acceptance

1. **Ownership and handoff (implemented).** Add the coordinator and scoped runner
   binding with fake providers. Test two devices, two tabs, concurrent
   starts, cancelled preparation, slow Inspector reads, legacy conflicts,
   secret revocation, project change and shutdown. Assert one native scope
   per target and no action before readiness. No visible UI change.
2. **Preview transport (measured).** Benchmark both candidates. Test authentication, grant rollover, partial
   records, bounded buffering, slow clients, cancellation and heartbeat
   loss. Verify no media or credentials in logs, traces or browser storage.
3. **HTTP delivery and Workbench (implemented).** Keep video opt-in. Test
   Freeze, Picker, document changes, rotation, hidden tabs, reload and
   Run/Debug/Step. Preserve the existing Workbench layout.
4. **Real-device acceptance (measured).** The Workbench trials
   cover Settings motion, freeze and resume, switching, simultaneous video,
   Android execution handoff and physical disconnection on both devices.
   Rapid iPhone reattachment can take substantially longer than first launch.
   Keep live playback opt-in.

Do not enable live preview by default until all admission paths enforce
the same policy. For gestures and step authoring, see [recording in Studio](studio.md#record-a-scenario).
