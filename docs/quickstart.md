# Quickstart

Try a real scenario on a simulated bookshelf, then create a project for your
own app. Library runs locally without a phone, rein, a model or an API key.

## Start Library

From the autocruise checkout with Python 3.12 or later and uv installed, run

```sh
uv sync --locked --extra studio
uv run --no-sync autocruise demo
```

If you already installed the wheel with the `studio` extra, run
`autocruise demo` directly. Open [Studio](http://127.0.0.1:7300/).
Use `--port 7301` if another Studio instance is running.

Choose **01-save.yaml** and click **Run**. The test opens *Passage*,
saves it and waits for confirmation. Look for **Passed** after step 3.
Open **Source** to see the test.

```yaml
name: Save a book
steps:
  - tap: { id: book-passage }
  - tap: { id: save-book }
  - expect: { visible: { text: Saved to reading list } }
```

Try **Step** twice and select the first row. Compare **Before** with
**After** to see how tapping the cover opened the book. Click **Step**
again to check the confirmation in step 3.

To investigate a failure, change the expected text to `Book returned`,
save and run again. Open **Runs** and check **Stop reason**. Restore the
original text and save. Each run starts with an empty reading list.

## Record a new scenario

1. Click **+** in Project. Enter `voyage` as the file name and choose
   **Create draft**. Recording appends to the current scenario.
2. If a recorded image is open, choose **Back to Inspector**. Choose
   **Reset** in Inspector if you have already interacted with the
   bookshelf. Click **Record** and wait for **Controlling device**.
3. Tap the cover with the sailboat and choose **Save to reading list**.
   Wait for **Saved to reading list**, then click **Stop**.
4. Check the two taps. In **Source**, add the following line under them,
   indented by two spaces so it is part of `steps`.

   ```yaml
     - expect: { visible: { id: saved } }
   ```

5. Save and choose **Run**. You can also [pick an expectation in
   Inspector](studio.md#record-a-scenario).

For a longer example, **02-remove.yaml** saves a book, visits the reading
list and confirms removal. To explore without recording, select **Control**.
Tap **Search titles** and use Library's on-screen keys.

## Replay from the terminal

The demo prints its project directory when it starts. From the source checkout,
use a second terminal to run the saved YAML with the same installation.

```sh
export AUTOCRUISE_ROOT="$PWD"
cd ~/.autocruise/library
uv run --project "$AUTOCRUISE_ROOT" --no-sync autocruise run scenarios/01-save.yaml
```

With the installed command, use `autocruise run scenarios/01-save.yaml`
inside the demo directory. Refresh **Runs** in Studio to see the result.
Opening the demo again keeps your edits. For a fresh copy, point
`autocruise demo --dir` at a new directory.

## Connect your own app

Library simulates the app screen and interactions. Its tests check the
sample app only. Create a separate project to test your device.

Follow the [device setup instructions](README.md#device-setup) to start
`rein serve` with an unlocked test device. From the autocruise checkout,
replace the example application ID with your bundle or package ID.

```sh
export AUTOCRUISE_ROOT="$PWD"
uv run --no-sync autocruise init ../tasks-e2e --app com.example.tasks
cd ../tasks-e2e
uv run --project "$AUTOCRUISE_ROOT" --no-sync autocruise studio --port 7301
```

Open [your workspace](http://127.0.0.1:7301/). Choose **New scenario** and
**Find devices**. Select your device and check the screen before interacting.
**Inspect** selects elements. **Control** and **Record** send real input.
See [Studio](studio.md) for live preview requirements and [the CLI guide](cli.md)
for replay and evidence options. AI features are [optional](ai-providers.md).
