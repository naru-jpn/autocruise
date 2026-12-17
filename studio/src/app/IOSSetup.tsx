import { useEffect, useRef, useState } from "react";
import { client, StudioError, unwrap, type Schema } from "../api/client";
import { Button } from "../components/ui/Controls";
import css from "./Inspector.module.css";

export function IOSSetup({ device, reconnect }: { device: Schema["DeviceInfo"]; reconnect: () => void }) {
  const physical = device.kind === "device";
  const [teams, setTeams] = useState<string[]>();
  const [choice, choose] = useState("");
  const [manual, edit] = useState("");
  const [prefix, setPrefix] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    if (physical) {
      client.GET("/devices/ios/signing", {signal: controller.signal}).then(unwrap)
        .then(({teams}) => {
          if (controller.signal.aborted) return;
          setTeams(teams);
          choose(teams.length === 1 ? teams[0]! : teams.length ? "" : "manual");
        }).catch(() => {
          if (!controller.signal.aborted) { setTeams([]); choose("manual"); }
        });
    }
    return () => { mounted.current = false; controller.abort(); };
  }, [physical]);

  const team = choice === "manual" ? manual.trim() : choice;
  const valid = !physical || (/^[A-Z0-9]{10}$/.test(team) &&
    (!prefix || /^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*$/.test(prefix)));
  async function setup() {
    if (!valid || busy) return;
    setBusy(true);
    fail("");
    try {
      const result = await client.POST("/devices/ios/setup", {
        body: {serial: device.serial, team: team || null, prefix: prefix || null},
      });
      if (!result.response.ok) unwrap(result);
      if (!mounted.current) return;
      if (document.hidden) {
        setBusy(false);
        fail("Agent ready. Retry the connection when you return to Studio.");
      } else reconnect();
    } catch (reason) {
      fail(reason instanceof StudioError ? reason.message : "Lost connection to Studio. Check the device and retry.");
      setBusy(false);
    }
  }

  return <div className={css.center}>
    <div className={css.setup}>
      <strong>{physical ? "Set up your iPhone" : "Set up iOS Simulator"}</strong>
      <p>{physical ? "Keep your iPhone unlocked and paired in Xcode. Enable Developer Mode and UI Automation if prompted."
        : "Build the agent with Xcode on this Mac. No development team is required."}</p>
      {physical && (!teams ? <p role="status">Checking development certificates…</p> : <>
        {teams.length > 0 && <label>Development team
          <select disabled={busy} value={choice} onChange={e => choose(e.target.value)}>
            {!choice && <option value="">Select a team</option>}
            {teams.map(id => <option key={id}>{id}</option>)}
            <option value="manual">Enter a Team ID…</option>
          </select>
        </label>}
        {choice === "manual" && <label>Apple Team ID
          <input disabled={busy} autoComplete="off" spellCheck={false} placeholder="10 characters"
            value={manual} onChange={e => edit(e.target.value.toUpperCase())} />
          <span>Find it under Membership details in your Apple Developer account.</span>
        </label>}
        <details><summary>Bundle ID prefix (optional)</summary>
          <label>Use the same prefix as an existing installation.
            <input disabled={busy} placeholder={"io.rein.agent." + (team || "TEAM_ID")} maxLength={150}
              value={prefix} onChange={e => setPrefix(e.target.value)} spellCheck={false} />
          </label>
        </details>
        <p>Xcode will build and sign the agent and may update provisioning profiles. Studio will install it on this device and connect.</p>
      </>)}
      {error && <p role="alert">{error}</p>}
      {busy ? <p role="status">{physical ? "Building and signing the agent…" : "Building the agent…"} Check Xcode for prompts.</p> :
        <div className={css.actions}>
          <Button variant="primary" disabled={!valid} onClick={setup}>Set up device</Button>
          <Button variant="quiet" onClick={reconnect}>Retry connection</Button>
        </div>}
    </div>
  </div>;
}
