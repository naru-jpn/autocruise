# Optional tools

Library, editing and linting work without rein or weigh. Run `autocruise setup`
for an interactive choice. Setup is the only step that installs tools or
downloads local model weights. No background service runs at login.

## Device automation

Use an existing [rein](https://github.com/naru-jpn/rein) server by starting
`rein serve`, or let autocruise start a managed copy on demand.

Until the first signed release, managed setup needs a trusted development
archive. Build it from the pinned rein revision following the
[build prerequisites](https://github.com/naru-jpn/rein/blob/main/docs/setup.md#building-archives-locally).
This example targets an Apple Silicon Mac.

```sh
git clone https://github.com/naru-jpn/rein.git
cd rein
git checkout --detach 96cff17318c93d19111beb8c1d6d1ea84bd18deb
make release
autocruise setup --device --rein-archive dist/rein_dev_darwin_arm64.tar.gz
```

Choose the archive matching your host OS and architecture. Keep
`checksums.txt` beside it. The checksum detects corruption. It cannot
authenticate an untrusted build. Setup runs the binary to check its build
and revision. Use development builds only on test devices.

Device setup also downloads the official [scrcpy-server v4.0](https://github.com/Genymobile/scrcpy/releases/tag/v4.0)
for Android live video. It verifies the SHA-256 digest before installing
the file alongside rein. If you already have managed rein, run
`autocruise setup --device` again to add or repair the server without
reinstalling rein. A verified copy is reused offline. Restart Studio after
setup and choose **Start live**. No extra flags are needed.
Removing managed rein also removes that copy of scrcpy-server.

Follow [rein's platform instructions](https://github.com/naru-jpn/rein/blob/main/docs/setup.md)
using `autocruise rein` in place of `rein`. Android needs Platform-Tools
on PATH, a running ADB server and an authorized USB connection or emulator. iOS needs Xcode.
For a physical iPhone, sign the agent with your Apple development team.

```sh
adb start-server
autocruise rein doctor android
autocruise rein setup ios --team ABCDE12345  # Replace with your team ID
autocruise rein doctor ios
autocruise rein devices
```

Run only the commands for your platform. In your project, run
`autocruise studio` and choose **Find devices**. The first device action
may install or refresh rein's agent. Removing a host tool leaves device
apps and signing settings alone.

## Local AI

On Apple Silicon, install [weigh](https://github.com/naru-jpn/weigh)
with uv and Git. Setup creates a separate Python 3.12 environment and
prepares the selected weights in the Hugging Face cache. Allow several GB
of free space. For a private checkout, configure Git HTTPS access first.

```sh
autocruise setup --ai --model weigh-2b-base
autocruise doctor --test-ai
```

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
autocruise setup --device --rein-archive "$REIN_ARCHIVE" --yes
autocruise doctor --json
autocruise run scenarios/login.yaml --json
autocruise uninstall --yes
```

Supply the trusted host archive and adjacent checksums on the runner.
Use `--yes` only after reviewing downloads and installation sources.
