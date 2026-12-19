import { useContext, useEffect, useState } from "react";
import { Pause, Play, RefreshCw, Circle, Scan, Square, Unplug } from "lucide-react";
import { RecordingContext } from "../recording/Recording";
import { ChooseDevice } from "./DeviceMenu";
import { deviceLabel, type useInspector } from "../api/inspector";
import { Button, IconButton } from "../components/ui/Controls";
import type { useControl } from "./useControl";
import { IOSSetup } from "./IOSSetup";
import { Picker } from "./Picker";
import css from "./Inspector.module.css";

type InspectorState = ReturnType<typeof useInspector>;

function Progress({label}: {label: string}) {
  const [start] = useState(Date.now);
  const [elapsed, update] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => update(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [start]);
  return <>{label}{elapsed >= 3 && <span aria-live="off"> · {elapsed}s</span>}</>;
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
  const recording = useContext(RecordingContext);
  const target = device ?? screen?.device;
  const canRecord = recording?.r && recording.steps?.model && !session;
  const canDecode = state.demo || typeof VideoDecoder !== "undefined";
  return <div className={css.inspector} onKeyDown={event => {
    if (event.key === "Escape" && frozen) {
      if (event.target instanceof HTMLInputElement && state.query) return;
      event.preventDefault();
      freeze(false);
    }
  }}>
    <div className={css.bar}>
      {device && !session && canDecode ?
        <div className={css.modes} role="group" aria-label="Device mode">
          <Button variant="quiet" aria-pressed={!control.wanted} onClick={control.stop}>Inspect</Button>
          <Button variant="quiet" aria-pressed={control.wanted}
            disabled={!state.controlGrant || state.connecting || control.review}
            onClick={() => control.begin()}>Control</Button>
        </div> : <><Scan /><strong>Inspect</strong></>}
      <span className={css.target}>{!device && target ? deviceLabel(target) : session ? "Execution" : ""}</span>
      {device && canRecord && recording?.r && (recording.r.grant ?
        <Button variant="quiet" onClick={recording.stop}><Square />Stop recording</Button> :
        <Button variant="quiet" disabled={!control.active || recording.r.busy || recording.r.loading ||
          !!recording.r.restore || !!recording.r.error || recording.r.doc.saving || !!recording.r.doc.conflict}
          onClick={() => recording.start()}><Circle />Record</Button>)}
      {device && !session && state.demo && <Button variant="quiet" disabled={control.wanted || state.connecting} onClick={()=>select(device)}>Reset</Button>}
      {device && !session && !state.demo && <IconButton label="Disconnect Inspector" onClick={() => select(undefined)}>
        <Unplug />
      </IconButton>}
    </div>
    {!device && !session ? <ChooseDevice state={state} /> :
      suppressed ? <div className={css.center}>Preview disabled for secret input.</div> :
      state.needsSetup && device?.platform === "ios" && !session ?
        <IOSSetup key={device.serial} device={device} reconnect={() => select(device)} /> :
      <div className={css.viewer}>
        {device && !session && <div className={css.identity}>{deviceLabel(device)}</div>}
        <div className={css.bar}>
          <strong className={state.live ? css.online : undefined}>{state.live ? "Live" : state.streaming ? "Starting live…" : state.refreshing ? <Progress label="Refreshing…" /> : error && !screen ? "Unavailable" : frozen ? "Frozen" : session ? paused ? "Paused" : "Execution" :
            screen ? "Snapshot" : state.selectionGrant ? "Reading screen…" : "Connecting…"}</strong>
          {screen && <Age timestamp={screen.captured_at} />}
          <span className={css.target} />
          {state.streaming && <Button variant="quiet" onClick={() => { control.stop(); state.stopLive(); }}>Stop live</Button>}
          {!frozen && !paused && !state.streaming && state.canStream && canDecode &&
            <Button variant="quiet" disabled={state.connecting || state.refreshing} onClick={state.startLive}>{state.connecting ? "Connecting…" : "Start live"}</Button>}
          {device && !session && !state.selectionGrant && error && !state.connecting &&
            <Button variant="quiet" onClick={() => select(device)}>Retry</Button>}
          {!state.streaming && (session ? paused : state.selectionGrant) && <IconButton label="Refresh screen" disabled={state.refreshing} onClick={() => refresh()}><RefreshCw /></IconButton>}
          <IconButton disabled={state.refreshing || (!screen && !state.live)} label={frozen ? session ? "Follow execution" : "Resume live" : "Freeze screen"}
            onClick={() => { control.stop(); freeze(!frozen); }}>{frozen ? <Play /> : <Pause />}</IconButton>
        </div>
        {state.streaming && <div className={css.stage} hidden={!state.live}>
          <canvas ref={state.attach} className={css.live} data-control={control.wanted}
            aria-label="Live device screen" onClick={() => { if (!control.wanted) freeze(true); }} />
          {control.mark && <svg className={css.feedback} aria-hidden="true">
            {control.mark.end && <line x1={control.mark.x} y1={control.mark.y}
              x2={control.mark.end.x} y2={control.mark.end.y} />}
            <circle cx={control.mark.x} cy={control.mark.y} r="9" />
          </svg>}
        </div>}
        {state.live && !session && !control.warning && <div className={css.status} role="status">
          {!control.wanted ? "Click to freeze, then select an element. No taps are sent." :
            control.message || (control.active ? "Controlling " + (target ? deviceLabel(target) : "device") + " · Esc to inspect" : "Enabling control…")}
        </div>}
        {state.live && control.warning && <div className={css.warning} role="alert">
          {control.warning}
          {control.review && <Button onClick={() => control.begin(true)}>I checked the screen · Enable control</Button>}
        </div>}
        {state.live ? null : screen ? <Picker state={state} screen={screen} /> :
          <div className={css.center} role={error ? "alert" : "status"}>{error || (state.streaming ? "Waiting for the first video frame…" : paused ?
            "Refresh to inspect the paused device." :
            device?.platform === "ios" && state.connecting && !state.selectionGrant ?
            <><Progress label="Starting the iOS agent…" /><p>Keep {deviceLabel(device)} unlocked. First launch can take a few minutes.</p>
              <Button onClick={() => select(undefined)}>Cancel connection</Button></> :
            session ? "Waiting for the next observation…" : <Progress label="Reading the device screen…" />)}</div>}
        {state.unavailable && !error && <div className={css.warning} role="status">
          {state.duplicateName ? "Two iPhones share a name. Rename one and start Live again." :
            session ? "Live unavailable. Following execution observations." :
            "Live unavailable. Check the USB connection and start Live again."}
          {!session && <Button variant="quiet" onClick={state.dismissFallback}>Keep snapshots</Button>}
        </div>}
        {!session && !state.unavailable && screen && !error && !frozen && !state.streaming &&
          <div className={css.status}>{canDecode ? "Read-only snapshots. Start live to control this device." :
            "Read-only snapshots. Live requires a browser with WebCodecs support."}</div>}
        {screen && error && <div className={css.warning} role="alert">{error} Showing the previous capture.</div>}
      </div>}
  </div>;
}
