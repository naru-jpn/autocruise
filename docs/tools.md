# Optional tools

Library, editing and linting work without rein or weigh. Run `autocruise setup`
for an interactive choice. Setup is the only step that installs tools or
downloads local model weights. No background service runs at login.

## Device automation

Run the following command on macOS or Linux (arm64 or x86-64):

```sh
autocruise setup --device
```

Setup downloads the compatible [rein release](https://github.com/naru-jpn/rein/releases)
for your computer. It checks the archive against the SHA-256 digest pinned in
autocruise before executing the CLI to verify the build and commit.
You can supply the same archive with `--rein-archive PATH` instead.
If you already run `rein serve`, you can use that server without installing
a managed copy. See [lifecycle and diagnostics](#lifecycle-and-diagnostics).

Device setup also downloads the official [scrcpy-server v4.0](https://github.com/Genymobile/scrcpy/releases/tag/v4.0)
for Android live video. It verifies the SHA-256 digest before installing
the file alongside rein. If you already have managed rein, run
`autocruise setup --device` again to add or repair the server without
reinstalling rein. A verified copy is reused offline. Restart Studio after
setup and select the device. No extra flags are needed.
Removing managed rein also removes that copy of scrcpy-server.

Choose your target below. With standalone rein, replace `autocruise rein`
with `rein` and run the commands on the Mac or Linux host running the server.

### Check device readiness

```sh
autocruise doctor --devices
autocruise doctor --serial SERIAL --json
autocruise rein -d SERIAL elements
```

Replace `SERIAL` with a listed identifier. The first two commands may start
the managed rein server. They list devices without starting agents or reading
screens. The last command forwards rein options and reads the selected screen.
Use `autocruise run --serial SERIAL` when multiple devices are connected.

Plain `doctor` leaves idle services stopped. Standby means devices have not
been checked. With `--devices`, an ambiguous selection, an unavailable target
or a missing required agent fails the check. Warnings (`!`, or `warning: true`
in JSON) cover optional prerequisites such as an unused simulator agent.
An external server exposes inventory only. Run `rein doctor` on that host.
Library projects stay local. A successful host diagnosis cannot verify
that the phone is unlocked or that an installed agent will launch.

### Android

Install Android SDK Platform-Tools, put `adb` on PATH and start an emulator
or connect an unlocked device with USB debugging enabled. Accept the USB
debugging prompt on the device.

```sh
adb start-server
autocruise rein doctor android
autocruise rein devices
```

### Physical iPhone

With managed rein, Studio can prepare the agent on your Mac.

1. Install Xcode, sign in with your Apple Account and choose a development
   team. Find its 10-character Team ID in your Apple Developer account under
   [Membership details](https://developer.apple.com/help/glossary/team-id/).
2. Connect the unlocked iPhone by USB, trust the Mac and enable Developer
   Mode. Pair it in Xcode and wait for preparation to finish. Enable UI
   Automation in Developer settings if available.
3. In Studio, choose **Find devices** and select the iPhone. If the agent
   needs setup, select a Team ID suggested by local Apple Development
   certificates or enter it manually. For an existing custom installation,
   expand **Bundle ID prefix** and enter the same prefix.
4. Choose **Set up device**. Xcode builds and signs the agent locally and
   may update provisioning profiles. Studio then connects to the selected
   device. Keep it unlocked and respond to any trust or UI Automation prompts.
   The first launch may take a few minutes. Live preview starts automatically
   in supported browsers.

**CLI alternative.** For standalone rein, run setup on the server Mac.
Replace `ABCDE12345` with your Team ID.

```sh
autocruise rein setup ios --team ABCDE12345
autocruise rein doctor ios
autocruise rein devices
```

Look for **device agent is available** and your iPhone in the device list.
A warning about the simulator alone does not block a physical device.
If you previously used a custom bundle prefix, pass the same
`--bundle-prefix` to setup. See [rein’s signing options](https://github.com/naru-jpn/rein/blob/main/docs/setup.md#physical-device).

After CLI setup, select the device or choose **Retry connection** in Studio.

### iOS Simulator

Install Xcode and a compatible simulator runtime, then boot a simulator.
Select it in Studio and choose **Set up device** if prompted, or use the
CLI below. No development team is required.

```sh
autocruise rein setup ios
autocruise rein doctor ios
autocruise rein devices
```

In your project, run `autocruise studio` and choose **Find devices**.
The first device action may install or refresh rein's agent. Removing
a host tool leaves device apps and signing settings alone.

## Local AI

On Apple Silicon, install [weigh](https://github.com/naru-jpn/weigh)
from [PyPI](https://pypi.org/project/weigh/) using uv. Setup installs the pinned
wheel with its SHA-256 hash in a separate Python 3.12 environment and
prepares the selected weights in the Hugging Face cache. Allow several GB
of free space.

```sh
autocruise setup --ai --model weigh-2b-base
autocruise doctor --test-ai
```

Look for `Synthetic inference completed` on the weigh check to confirm that
local inference works. `--test-ai` adds inference to the full diagnostic.
If you have only set up weigh and no rein server is available, the **Device**
check fails and `doctor` exits with code 1 even when inference succeeds.

Choose `weigh-4b-base` instead to use the larger preset. Explicit project
and provider model settings take precedence and must match the running
server. Managed inference runs with `HF_HUB_OFFLINE=1`. If the cache is
cleared, run setup again with `--update`. [Remote providers](ai-providers.md)
do not require a local model.

## Lifecycle and diagnostics

- `autocruise doctor` inspects configuration and reachable services without
  starting them. **Standby** means the device connection has not been tested.
  `--test-ai` explicitly requests synthetic inference and may incur charges.
- Studio and CLI commands reuse compatible servers on 127.0.0.1 (rein on
  7200, weigh on 8000). Managed servers start when a client needs them.
  A conflicting listener or model produces an error. External processes
  are never stopped by autocruise.
- Each command or Studio process holds a shared lock after first use.
  After the last client exits, managed rein stops after about two seconds
  and weigh after 30 seconds to allow reuse between commands.
- Managed tools and the latest service logs live in `~/.autocruise/tools`.
  Each install keeps its own `server.log`. Review logs before sharing them.
- To use a token, set `REIN_SERVE_TOKEN` for device access or configure
  a [named provider](ai-providers.md) with `api_key_env` for weigh.
- For local development, run your own server and set
  `AUTOCRUISE_AUTOSTART=0` to prevent fallback. Use `REIN_URL` and
  `WEIGH_URL` for other ports. Only default loopback endpoints support
  automatic startup. See the [security policy](../SECURITY.md).

## Updates and removal

Use `--update` with the same setup command to reinstall the versions pinned
by your installed autocruise. A failed installation leaves the previous
version of that tool active. Close active clients before replacing tools.

```sh
autocruise uninstall --ai      # Remove only managed weigh
autocruise uninstall           # Remove all remaining managed tools
uv tool uninstall autocruise   # Remove the CLI and Studio
```

Projects, shared model weights and external tools remain on disk.

## CI

Use an absolute, job-specific `AUTOCRUISE_TOOLS_HOME` for isolation.
Use separate runners or explicit external endpoints for concurrent jobs
that need different versions on the same host.

```sh
export AUTOCRUISE_TOOLS_HOME="$RUNNER_TEMP/autocruise-tools"
autocruise setup --device --yes
autocruise doctor --json
autocruise run scenarios/login.yaml --json
autocruise uninstall --yes
```

Use `--yes` only after reviewing downloads and installation sources.
