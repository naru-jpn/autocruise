import { useEffect, useState } from "react";
import { Pause, Play, RefreshCw, Scan, Smartphone, Unplug } from "lucide-react";
import { client, StudioError, unwrap, type Schema } from "../api/client";
import { deviceLabel, type useInspector } from "../api/inspector";
import { Button, IconButton } from "../components/ui/Controls";
import type { useControl } from "./useControl";
import { IOSSetup } from "./IOSSetup";
import { Picker } from "./Picker";
import css from "./Inspector.module.css";

type InspectorState = ReturnType<typeof useInspector>;

function ChooseDevice({ select }: Pick<InspectorState, "select">) {
  const [devices, setDevices] = useState<Schema["DeviceInfo"][]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function find() {
    setBusy(true);
    setError("");
    setDevices(undefined);
    try {
      setDevices(unwrap(await client.GET("/devices")));
    } catch (e) {
      setError(e instanceof StudioError ? e.message : "Could not reach Studio.");
    } finally {
      setBusy(false);
    }
  }
  return <div className={css.center}>
    <Smartphone />
    <strong>{devices?.length ? "Select a device" : devices ? "No devices found" : "Inspect a device"}</strong>
    {error ? <p role="alert">{error}</p> : devices?.length ?
      devices.map(d => <Button key={d.serial} onClick={() => select(d)}>{deviceLabel(d)}</Button>) :
      <p>Connect an unlocked device and choose Find devices. For first-time setup, run <code>autocruise setup --device</code>.</p>}
    <Button disabled={busy} variant={devices?.length ? "quiet" : "standard"} onClick={find}>
      {busy ? "Finding devices…" : devices ? "Search again" : "Find devices"}
    </Button>
  </div>;
}

function Age({ timestamp }: {timestamp: number}) {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor(now / 1000 - timestamp));
  return <span>{seconds ? seconds + "s ago" : "Just now"}</span>;
}

export function Inspector({ state, control }: { state: InspectorState; control: ReturnType<typeof useControl> }) {
  const { setVisible, device, select, session, screen, error, frozen, freeze, refresh } = state;
  useEffect(() => {
    setVisible(true);
    return () => setVisible(false);
  }, [setVisible]);

  const paused = session?.latest.state === "paused";
  const suppressed = session?.evidence_suppressed;
  const target = screen?.device ?? device;
  return <div className={css.inspector} onKeyDown={event => {
    if (event.key === "Escape" && frozen) {
      if (event.target instanceof HTMLInputElement && state.query) return;
      event.preventDefault();
      freeze(false);
    }
  }}>
    <div className={css.bar}>
      {device && !session && (state.demo || typeof VideoDecoder !== "undefined") ?
        <div className={css.modes} role="group" aria-label="Device mode">
          <Button variant="quiet" aria-pressed={!control.wanted} onClick={control.stop}>Inspect</Button>
          <Button variant="quiet" aria-pressed={control.wanted}
            disabled={!state.controlGrant || state.connecting || control.review}
            onClick={() => control.begin()}>Control</Button>
        </div> : <><Scan /><strong>Inspect</strong></>}
      <span className={css.target}>{target ? deviceLabel(target) : session ? "Execution" : ""}</span>
      {device && !session && state.demo && <Button variant="quiet" disabled={control.wanted || state.connecting} onClick={()=>select(device)}>Reset</Button>}
      {device && !session && !state.demo && <IconButton label="Disconnect Inspector" onClick={() => select(undefined)}>
        <Unplug />
      </IconButton>}
    </div>
    {!device && !session ? <ChooseDevice select={select} /> :
      suppressed ? <div className={css.center}>Preview disabled for secret input.</div> :
      state.needsSetup && device?.platform === "ios" && !session ?
        <IOSSetup key={device.serial} device={device} reconnect={() => select(device)} /> :
      <div className={css.viewer}>
        <div className={css.bar}>
          <strong>{state.live ? "Live" : state.refreshing ? "Refreshing…" : error && !screen ? "Unavailable" : frozen ? "Frozen" : session ? paused ? "Paused" : "Execution" :
            screen ? "Snapshot" : "Connecting…"}</strong>
          {screen && <Age timestamp={screen.captured_at} />}
          <span className={css.target} />
          {state.streaming && !state.live && <span role="status">Starting live…</span>}
          {state.streaming && <Button variant="quiet" onClick={() => { control.stop(); state.stopLive(); }}>Stop live</Button>}
          {!frozen && !paused && !state.streaming && state.canStream && (state.demo || typeof VideoDecoder !== "undefined") &&
            <Button variant="quiet" disabled={state.connecting} onClick={state.startLive}>{state.connecting ? "Connecting…" : "Start live"}</Button>}
          {device && !session && !state.selectionGrant && error && !state.connecting &&
            <Button variant="quiet" onClick={() => select(device)}>Retry</Button>}
          {!state.streaming && (session ? paused : state.selectionGrant) && <IconButton label="Refresh screen" disabled={state.refreshing} onClick={() => refresh()}><RefreshCw /></IconButton>}
          <IconButton disabled={!screen && !state.streaming} label={frozen ? session ? "Follow execution" : "Resume live" : "Freeze screen"}
            onClick={() => { control.stop(); freeze(!frozen); }}>{frozen ? <Play /> : <Pause />}</IconButton>
        </div>
        {state.streaming && <div className={css.stage} hidden={!state.live}>
          <canvas ref={state.canvas} className={css.live} data-control={control.wanted}
            aria-label="Live device screen" onClick={() => { if (!control.wanted) freeze(true); }} />
          {control.mark && <svg className={css.feedback} aria-hidden="true">
            {control.mark.end && <line x1={control.mark.x} y1={control.mark.y}
              x2={control.mark.end.x} y2={control.mark.end.y} />}
            <circle cx={control.mark.x} cy={control.mark.y} r="9" />
          </svg>}
        </div>}
        {state.live && !session && !control.warning && <div className={css.status} role="status">
          {!control.wanted ? "Click to freeze and inspect" :
            control.message || (control.active ? "Controlling device · Esc to inspect" : "Enabling control…")}
        </div>}
        {state.live && control.warning && <div className={css.warning} role="alert">
          {control.warning}
          {control.review && <Button onClick={() => control.begin(true)}>I checked the device · Enable control</Button>}
        </div>}
        {state.live ? null : screen ? <Picker state={state} screen={screen} /> :
          <div className={css.center} role={error ? "alert" : "status"}>{error || (paused ?
            "Refresh to inspect the paused device." :
            device?.platform === "ios" && state.connecting && !state.selectionGrant ?
            "Connecting to the iOS agent… First launch may take a few minutes." :
            session ? "Waiting for the next observation…" : "Reading the device screen…")}</div>}
        {state.unavailable && !error && <div className={css.warning} role="status">
          Live video unavailable. {session ? "Following execution observations." : "Using snapshots."}
        </div>}
        {screen && error && <div className={css.warning} role="alert">{error} Showing the previous capture.</div>}
      </div>}
  </div>;
}
