# Live authoring capture study

Historical study · December 16, 2026

This study describes the snapshot prototype. For current behavior, see
[capture sessions](studio-capture-session.md) and [Studio](studio.md).

**Decision proposed for prototyping.** Separate the moving preview from the
observation used to select an element. Test an independent video source
before committing to a live scrolling experience. Keep JPEG snapshots as
a fallback. Studio currently polls for observations.

## What happens during a swipe?

On one USB-connected iPhone, **none of 14 concurrent capture requests
returned before the swipe response**. A faster snapshot helps after the
gesture. It still leaves the user without visual confirmation during it.

In Settings, alternate vertical swipes at x = 196 between y = 639 and 213
points, requesting 300 ms per gesture. Start the first capture on a second
thread 60 ms after dispatch. Measure elapsed host time from dispatch through
receipt of the entire response. Alternate the first capture in an ABBA
pattern twice to balance directions.

| Event | Samples | Median (ms) | Range (ms) |
| --- | ---: | ---: | ---: |
| Swipe response | 8 | 640 | 631–644 |
| First JPEG, explicit scale | 4 | 780 | 776–782 |
| First observation, logical JPEG and elements | 4 | 1,061 | 1,058–1,070 |

An earlier six-swipe test at x = 164, y = 560 ↔ 310 gave similar results
(638 ms for the action, 781 ms for the first JPEG). These are response
times. They do not measure the moment of touch or the first visible pixel.

After the first response, consecutive JPEGs arrived about 95–100 ms apart
during motion. Twelve idle Settings captures took 91.6 ms at the median
and 93.9 ms at p95. Throughput depends on the screen.

### When can the picker resume?

After the first capture, request explicit-scale JPEGs back to back until
at least 2.65 seconds from dispatch, then request a final observation.
Sample grayscale every nine pixels across the middle 60% of the image
height, excluding 20 pixels on either side. Count absolute changes above
15 on a 0–255 scale between adjacent images.

- The idle comparison showed zero change.
- In all four runs scrolling down the list, 4.7–4.9% of samples still
  changed around 2.7 seconds. The final observation differed again.
- In the reverse direction, the first unchanged pair appeared at
  2.31–2.44 seconds and the sampled region stayed stable.

This detects visual differences, including unrelated animations. It cannot
prove that scrolling ended. A fixed delay would be unreliable. Test local
motion over consecutive frames, then verify the target against a fresh
observation. Include a list with animated cells and a late overlay in the
next test. If stability is uncertain, keep selection paused and offer a
manual refresh.

## Snapshot baseline

One physical iPhone running iOS 26.5.2, portrait 393 × 852 points at 3×.
On the Home Screen (28 elements), warm each rein route once, then issue
20 serial requests without pacing using a persistent local HTTP client.
Measure from request start to full body receipt with a monotonic clock.
Use nearest-rank p95 and median body size. Rates count responses, including
duplicate images. No screen images or element text were retained.

| Device route / options | Pixels | Median ms | p95 ms | Requests/s | KiB |
| --- | --- | ---: | ---: | ---: | ---: |
| screenshot JPEG logical Q75 | 393 × 852 | 239.6 | 241.8 | 4.18 | 79.5 |
| screenshot JPEG logical Q40 | 393 × 852 | 237.9 | 239.4 | 4.21 | 37.3 |
| screenshot JPEG logical Q90 | 393 × 852 | 239.4 | 242.8 | 4.18 | 104.6 |
| screenshot JPEG scale 1/3 Q75 | 393 × 852 | 147.6 | 148.4 | 6.78 | 79.4 |
| screenshot JPEG scale 1/3 Q40 | 393 × 852 | 146.0 | 147.4 | 6.84 | 37.3 |
| screenshot JPEG scale 0.2 Q60 | 236 × 512 | 143.6 | 145.1 | 6.95 | 28.0 |
| screenshot JPEG native Q75 | 1178 × 2556 | 154.5 | 155.6 | 6.48 | 364.3 |
| screenshot PNG logical | 393 × 852 | 260.8 | 267.5 | 3.83 | 518.6 |
| elements | — | 141.0 | 149.0 | 7.11 | 4.9 |
| tree | — | 148.1 | 153.4 | 6.77 | 66.4 |
| observe JPEG logical Q75 | 393 × 852 | 333.8 | 339.7 | 3.00 | 111.0 |
| observe JPEG scale 1/3 Q75 | 393 × 852 | 329.8 | 336.3 | 3.03 | 110.7 |
| info | — | 52.1 | 54.1 | 19.31 | 0.1 |

For the explicit JPEG use `screenshot?format=jpeg&scale=0.3333333333333333&quality=75`.
For the logical variant replace the scale parameter with `logical=1`.
Reducing quality mostly saved bytes. Explicit scale reduced median snapshot
time by 38% at the same dimensions. Read scale from device metadata and
revalidate geometry on rotation, reconnection or size changes.

## Studio baseline

In headless Chromium on the same Home Screen, measure 12 Workbench
observations after one warm-up. Median HTTP time was 469.6 ms. Median
image decode time was 0.2 ms. Fetch through decode took 473.8 ms
(455–487 ms). Medians are computed independently. Actual request starts
were about 0.53–0.56 seconds apart at first, backing off to one and then
two seconds on unchanged content. This test excludes display presentation
and does not establish a latency guarantee under load.

## Why capture waits

Source inspection used the local rein checkout at 2171817. The running
binary's exact revision was not verified.

- rein's `internal/server/server.go` holds a per-device operation mutex.
  The iOS agent dispatches commands synchronously on the main queue and
  captures through XCUIScreen. The Android agent also serializes handlers.
  Changing the HTTP transport alone retains this ordering.
- In rein's `device/screen.go`, logical screenshots can trigger an extra
  device info lookup. Explicit scale skips it. Observations already have
  screen metadata and read the hierarchy and screenshot sequentially.
  Motion between these reads can invalidate a target.
- [Studio's inspector](../src/autocruise/studio/services/inspector.py)
  resolves device information and requests an observation on each capture.
  The [capture scheduler](../studio/src/api/capture.ts) backs off on idle
  screens. Browser decode contributed little to the measured delay.

## Next experiment

1. On macOS, test the USB screen source used by the
   [iOS playback helper](../src/autocruise/devices/audio.py) via
   [CoreMediaIO](https://developer.apple.com/documentation/coremediaio/kcmiohardwarepropertyallowscreencapturedevices).
   Discovery returned one external muxed candidate. Device identity was
   unconfirmed and video authorization was undetermined. No video session
   was opened. Verify device binding and authorization before capture.
   Check rein connectivity during startup and coexistence with audio.
2. Keep rein's command serialization. Stream only the newest preview frame,
   dropping stale frames. Show the input gesture immediately in Studio,
   leave screen movement to the device, and suppress stale hit targets.
   Avoid queuing repeated gestures or retrying uncertain actions.
3. Compare preview frames before the swipe response, distinct frames per
   second during motion, input-to-visible-change latency, and time from
   stability to a usable picker. Trial goals are 10–15 fps during motion
   (30 preferred), visible change within 250 ms and a fresh observation
   within 500 ms of stability. Measure end to end, including presentation.
4. Without a verified stream, use a single in-flight scaled JPEG request,
   give input priority, and refresh the observation after motion settles.
   Discard responses from older gestures or device sessions. Recheck
   geometry and target continuity before allowing selection or recording.
5. Repeat on Android hardware separately. A possible independent source is
   [MediaProjection](https://developer.android.com/media/grow/media-projection),
   which requires user consent. No Android performance was measured.
