# Capture lifecycle

The [capture package](../src/autocruise/devices/capture) defines an internal
provider API for one resolved device. The iOS and Android adapters are available for internal use.
Studio integration is separate. Existing CLI runs still use the configured audio source.
Runs without capture can skip this layer entirely.

## Plan before playback

Choose the outputs required by the operation before starting playback.
Only request audio if verification needs it. Changing the native output
set can interrupt the app under test. If another output becomes necessary,
wait for a safe boundary, close the old scope and prepare a new plan.

The following example assumes a resolved device and a provider. The caller
owns both the capture scope and its subscriptions.

```python
from autocruise.devices.capture import CapturePlan, open_capture

plan = CapturePlan(video=True, audio=True)
with open_capture(device, provider, plan) as capture:
    with capture.audio() as audio:
        audio.wait_ready(timeout=3)
        with capture.video() as video:
            configuration = video.read(timeout=3)
            # Check for StreamEnded before initializing the decoder.
        # Closing the preview leaves the audio subscription active.
        snapshot = audio.snapshot(window_ms=500)
```

Opening a subscription starts delivery immediately. Use a context manager
or call `close()`. The first reader starts one producer per channel. Further
readers share it and have independent buffers. The last close stops delivery.
The outer scope invalidates outstanding readers and stops both channels
before releasing native resources, including on exceptional exit.

Each reader has a unique `generation`. Associate asynchronous work with
that reader and discard results after switching readers. Callbacks from
an earlier forwarding lifetime cannot reach a new one. Provider delivery
runs independently of the lock used for startup and teardown, so a producer
can publish during startup and join its worker during shutdown.

## Video

Emit a `VideoConfiguration` with pixel dimensions and Annex B parameter
sets, then complete H.264 access units in decode order. Set `keyframe`
only for an independently decodable random access point. Presentation
timestamps use source microseconds. Emit a new configuration whenever
dimensions or parameter sets change. Revalidate device coordinates
before resuming input after rotation.

Readers get the configuration immediately before their first keyframe.
A new configuration clears queued data. Each reader buffers at most 60
events and 8 MiB of packet payload. On overflow, only that reader discards
the backlog and waits for a keyframe. The decoder must reset whenever
it reads a configuration, even if the dimensions match. A read timeout
can mean a static screen and leaves the subscription open.

## Audio

The provider converts native samples to signed 16-bit little-endian mono
PCM at 16 kHz before emitting `AudioChunk`. Mark a discontinuity on a gap
or clock reset so the next window cannot span it. Each subscription sees
only samples received since it opened or the last discontinuity.

`AudioStream` implements the existing `AudioSource` interface. A
`ReinClient` borrows this source. Its owner must keep it open through
observation. `wait_ready()` waits for the first samples. A snapshot
before any samples raises `CaptureNotReady`. A snapshot may contain less
than the requested window. Check duration and freshness for the intended
assertion. `last_pts_us` belongs to the source clock.

PCM delivery alone cannot establish audibility. A capture policy can yield
silent PCM while the app plays sound. Verify a positive signal on the same
path before treating silence as evidence that an action muted playback.

## iOS USB capture on macOS

Use `provider = IosCaptureProvider()` from `autocruise.devices.capture`
with the example above. Connect the target iOS device over USB and trust the Mac.
Install Xcode Command Line Tools and the libimobiledevice utilities
(`idevice_id` and `ideviceinfo`). The host process needs macOS camera
permission to access the muxed screen source. The helper selects an
external iOS screen and takes app audio from the same input. It never
selects a microphone or webcam.

Multiple iPhones can stay connected. The provider checks the selected serial
against the USB list, then matches its name exactly to one available iOS
screen. The selected name must be unique among USB devices. The provider
checks again after discovery and before delivering media. If names collide
or cannot be read, give the phones distinct names and check USB access.
An optional filter can narrow the selection but cannot redirect capture. The Swift source ships in the
wheel and compiles on first use under `~/.cache/autocruise`. The existing
CLI audio recorder shares this helper in audio-only mode and keeps its
optional name or ID filter. It does not require libimobiledevice.

Each preparation opens one AVFoundation session with just the planned
outputs. The helper forwards native H.264 in Annex B format and converts
audio to PCM. Acknowledgements on each output queue separate successive
subscriptions. Reopening video waits for fresh parameter sets and an IDR.
Audio timestamps that differ from the expected next sample by more than
2 ms start a new window. No media is written to disk by the provider.

Keep the scope open across preview changes. Opening or closing the USB
source can briefly interrupt rein connectivity and rapid reopening may
delay device discovery. If the source is missing during preparation, the
provider checks the USB identity again and retries discovery once. It never
replays device actions. Check control readiness with a read-only operation
before acting. If the helper ends, close the scope and verify the device
again before preparing a new one.

In a single-device USB test, switching subscriptions during a ten-second
440/880 Hz sequence preserved playback in both directions. Closing the
whole session and waiting two seconds between runs sometimes led to
`source_missing` even after a retry. With twelve seconds between runs,
combined capture, video alone, audio alone and CLI audio all started.
These timings describe one host and phone. Prefer keeping a prepared
session alive over relying on a fixed delay.

## Android USB capture

Connect an authorized physical device with USB debugging enabled. Put
`adb` on PATH or set `ANDROID_HOME`. [Device setup](tools.md#device-automation)
downloads [scrcpy-server-v4.0](https://github.com/Genymobile/scrcpy/releases/tag/v4.0)
from the official release and verifies the SHA-256 digest pinned in
[the protocol module](../src/autocruise/devices/capture/_scrcpy.py).
Studio finds the managed copy at startup. Capture verifies the bytes again
before transferring them over USB. No download occurs during capture.

When using the Python API directly, pass the server path to the provider.

```python
from pathlib import Path
from autocruise.devices.capture import AndroidCaptureProvider, CapturePlan, open_capture

provider = AndroidCaptureProvider(Path("/path/to/scrcpy-server-v4.0"))
with open_capture(device, provider, CapturePlan(video=True)) as capture:
    with capture.video() as video:
        first = video.read(timeout=5)
```

Preparation verifies the server and binds the resolved serial to a unique
authorized ADB USB transport. Multiple phones may be connected. Prepare a
new scope after reconnecting. The first reader on each channel starts a
separate server over an ephemeral ADB forward. Readers of the same channel
share that server. After the codec handshake, the host removes the temporary
JAR while USB is available. Closing the last reader stops its server, removes
its forward and retries any failed removal. Losing USB during startup can
still interrupt cleanup. Input remains with rein.

- Video uses H.264, a maximum long edge of 1520 pixels, a 4 Mbps target
  and a 60 fps cap. A static display may produce no frames. Rotation
  requires a new configuration and keyframe.
- Audio requires Android 13 or later. Request `audio=True` in the plan
  and wait for PCM before triggering playback. The server duplicates
  eligible playback, which can include other apps. Use an isolated test
  device. No microphone or output redirection fallback is enabled.
  A low-pass filter precedes conversion from 48 kHz stereo to 16 kHz
  mono. The filter adds 0.5 ms of delay. Gaps over 2 ms reset its state
  and the verification window.
- On a Pixel 4 running Android 13, toggling video twice during a ten-second
  tone sequence preserved both tones. Closing audio twice left video
  running. With playback capture disabled by the test app, PCM continued
  to arrive and all 155 measured 20 ms windows were silent.

## Switching devices and recovering from loss

Keep subscriptions and decoder state scoped to their device. When switching
the preview, invalidate the outgoing generation, close its subscription
and wait for a fresh configuration and keyframe from the incoming reader.
If verification is still running, leave its audio subscription open. Release
the whole scope once its work is complete.

| Observation | Response |
| --- | --- |
| Video read timed out | Keep the subscription open. A static or sleeping screen may have no updates. |
| One Android server ended | Release its readers. If the USB transport is still valid, reopen that channel. |
| iOS helper exited | Both channels end. Close the scope and resolve the device again before preparing a new one. |
| USB transport changed or device disappeared | Invalidate the whole scope. Resolve the selected device again and check rein readiness. |

On recovery, discard old samples and queued preview work. Resume verification
only after fresh samples arrive. Check the current device state before
deciding how to continue an interrupted action.

## Provider obligations

- Bind to the resolved device. Fail if device identity is ambiguous.
- Prepare only planned outputs. Keep audio and video independently
  subscribable. For iOS, prepare required native outputs together and gate
  forwarding. For Android, prefer separate producers so stopping preview
  cannot stop audio verification. Gating delivery leaves acquisition active.
  End the acquisition scope if permission or consent is withdrawn.
- Serialize events within each channel. Clean up partial startup inside
  the provider. Signal `StreamEnded` on loss or failure with a diagnostic
  code free of media or identifiers. Report provider-wide loss on both
  active channels. Do not replay uncertain device actions.
- Video reads return the terminal event until closed. Audio reads raise
  `CaptureError` and discard stale samples. Release all ended subscriptions
  before reopening that channel. At a device change, release the whole scope.

Run the contract and adapter tests without hardware using the following command.

```sh
python -m pytest tests/unit/test_capture.py tests/unit/test_ios_capture.py tests/unit/test_android_capture.py
```
