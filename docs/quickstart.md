# Quickstart

Try a real scenario on a simulated bookshelf, then create a project for your
own app. Library runs locally without a phone, rein, a model or an API key.

## Start Library

[Install autocruise with Studio](../README.md#installation), then run

```sh
autocruise demo
```

Open [Studio](http://127.0.0.1:7300/).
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
   bookshelf. Choose **Control**, then **Record** in Inspector.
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

In a second terminal, switch to the project directory printed by the demo.
With the default location, run

```sh
cd ~/.autocruise/library
autocruise run scenarios/01-save.yaml
```

Refresh **Runs** in Studio to see the result.
Opening the demo again keeps your edits. For a fresh copy, point
`autocruise demo --dir` at a new directory.

## Connect your own app

Library simulates the app screen and interactions. Its tests check the
sample app only. Create a separate project to test your device.

Follow the [device setup instructions](README.md#device-setup) and unlock
your test device. Choose a parent directory
for the new project and replace the example ID with your bundle or package ID.

```sh
autocruise init tasks-e2e --app com.example.tasks
cd tasks-e2e
autocruise studio --port 7301
```

Open [your workspace](http://127.0.0.1:7301/). Choose **New scenario** and
**Find devices**. Select your device and check the screen before interacting.
**Inspect** is read-only. Choose **Control** to send real input and
**Record** to add those actions to the scenario.
See [Studio](studio.md) for live preview requirements and [the CLI guide](cli.md)
for replay and evidence options. AI features are [optional](ai-providers.md).

## Practice common app workflows

Create a fresh Library demo if you already have an older copy. Choose a new
directory so that your edited scenarios stay intact.

```sh
autocruise demo --init-only --dir library-practice
cd library-practice
autocruise lint scenarios --strict
autocruise run
```

| Example | What to verify |
| --- | --- |
| [Save](../src/autocruise/demo/example/scenarios/01-save.yaml) | Wait for the confirmation after tapping Save. |
| [List and detail](../src/autocruise/demo/example/scenarios/02-remove.yaml) | Reopen a saved item, confirm removal and check the empty list. |
| [Search](../src/autocruise/demo/example/scenarios/03-search.yaml) | Enter a query, check that unrelated results disappear and verify the title on the detail page. |
| [Cancel a dialog](../src/autocruise/demo/example/scenarios/04-cancel.yaml) | Dismiss a confirmation dialog and verify that the item remains in the list. |

Try `autocruise run scenarios/03-search.yaml --var query=orb` for a partial match.
Change the query to `Passage` to see the expectation fail.

### Sign in to your own test app

Copy the [sign-in template](examples/sign-in.yaml) to your app project's
`scenarios/` folder. Replace the IDs in Inspector and start signed out.
Supply `TEST_EMAIL` and `TEST_PASSWORD` through your test environment or CI
secret store. Use a dedicated test account. The Library demo has no login.

```sh
autocruise lint scenarios/sign-in.yaml --strict
autocruise run scenarios/sign-in.yaml --recovery none --ai-assert off
```

[Secret input](scenario-spec.md#flows-variables-and-secrets) disables run
evidence. Keep triage off. A read-only profile blocks typing.
