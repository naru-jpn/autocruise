import { useEffect, useRef, useState } from "react";
import { client, StudioError, unwrap, type Schema } from "./client";
import { captureQueue, nextDelay, sameScreen } from "./capture";
import type { useExecution } from "./sessions";

import { useLive } from "./live";
import { pointSelection, type Point, type Selection } from "../app/hitTest";

type Screen = Schema["Screen"];
export type Preview = Screen & { pixels: [number, number] };
export type Device = Schema["DeviceChoice"] & { duplicate?: boolean };

export function deviceLabel(device: Device) {
  if(device.platform==="demo")return "Library · Demo";
  const platform = device.platform === "ios" ? "iOS" : device.platform;
  const name = device.model || device.name;
  const suffix = !name || device.duplicate ? " · " + device.serial.slice(-6) : "";
  return (name || [platform, device.kind].join(" ").trim()) + suffix;
}

export function useInspector(execution: ReturnType<typeof useExecution>, runs: boolean, demo=false) {
  const [device, setDevice] = useState<Device>();
  const [lost, setLost] = useState<Device>();
  const [duplicateName, setDuplicateName] = useState(false);
  const [ticket, setTicket] = useState<{grant: string; owner: string}>();
  const [wantsLive, setLive] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const resumeVideo = useRef(false);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [connecting, connect] = useState(false);
  const attempt = useRef(0);
  const [visible, setVisible] = useState(false);
  const [foreground, setForeground] = useState(!document.hidden);
  const [pin, setPin] = useState<Preview>();
  const [selection, setSelection] = useState<Selection>();
  const [zoom, setZoom] = useState<number | null>(null);
  const [panel, setPanel] = useState("closed");
  const [query, setQuery] = useState("");
  const freezeNext = useRef(false);
  const native = useRef(false);
  const generation = useRef(0);
  const [refreshing, setRefreshing] = useState(false);
  const [screen, display] = useState<Preview>();
  const [error, fail] = useState("");
  const [manual, refresh] = useState(0);
  const consumed = useRef(0);
  const [queue] = useState(captureQueue);
  const session = execution.active ? execution.snapshot : undefined;
  const sessionId = session?.latest.session_id;
  // A paused Refresh produces an SSE update too. Do not cancel the request
  // that is fetching that exact frame when the sequence number advances.
  const number = pin ? 0 : session?.latest.observation ?? 0;
  const paused = session?.latest.state === "paused";
  const enteringPause = paused && session?.latest.kind === "session.paused";
  useEffect(() => {
    if (sessionId && !paused) {
      setPin(undefined);
      setSelection(undefined);
    }
  }, [sessionId, paused, session?.latest.parent_index]);
  const suppressed = session?.evidence_suppressed;
  const serial = device?.serial;
  const enabled = visible && foreground && !runs && !suppressed && execution.session.isSuccess &&
    !execution.action.isPending;
  const owner = sessionId ?? serial;
  const frozen = !!pin;
  const current = screen && (sessionId ? screen.id.startsWith(sessionId + "-") :
    screen.source === "device" && screen.device.serial === serial) ? screen : undefined;

  useEffect(()=>{
    if(!demo || !foreground || sessionId || runs || !visible || device) return
    let disposed=false
    client.GET("/devices").then(unwrap).then(devices=>{
      const library=devices.find(item=>item.platform==="demo")
      if(!disposed && library)select(library)
    }).catch(()=>{if(!disposed)fail("Could not open Library.")})
    return ()=>{disposed=true}
  },[demo,foreground,sessionId,runs,visible,device])
  const grant = ticket && ticket.owner === owner ? ticket.grant : undefined;
  // Keep the reader attached through Run admission so the coordinator
  // can transfer a non-sensitive video plan to the execution.
  const streaming = visible && foreground && !runs && !suppressed && wantsLive && !frozen && !paused && !!grant;
  const { attach, canvas, latest, live, stopSource } = useLive(streaming ? grant : undefined, (expired, duplicate) => {
    setLive(false);
    if (expired) disconnect();
    else {
      setDuplicateName(!!duplicate);
      setUnavailable(true);
    }
  });
  const shown = current && foreground && !suppressed && !streaming && (sessionId || grant) ? pin ?? current : undefined;

  function disconnect() {
    select(undefined);
    if (!sessionId && !demo) setLost(device);
  }

  function select(next?: Device) {
    setLost(undefined);
    setDuplicateName(false);
    ++attempt.current;
    generation.current++;
    setTicket(undefined);
    freezeNext.current = false;
    resumeVideo.current = false;
    setUnavailable(false);
    fail("");
    setNeedsSetup(false);
    setDevice(next);
    setLive(false);
    connect(false);
    display(undefined);
    setPin(undefined);
    setSelection(undefined);
    if (next) void acquire(next.serial, false, next);
  }

  async function acquire(target: string, execution: boolean, deviceForLive?: Device) {
    const id = ++attempt.current;
    connect(true);
    try {
      const result = unwrap(await client.POST("/selections", {
        body: {kind: execution ? "execution" : "device", target,
          live: !execution && !demo && deviceForLive?.platform === "ios" &&
            deviceForLive.kind === "device" && typeof VideoDecoder !== "undefined"}, signal: AbortSignal.timeout(execution ? 10000 : 200000),
      }));
      if (id !== attempt.current || document.hidden) {
        release(result.grant);
        if (id === attempt.current && !execution) fail("Connection paused while Studio was hidden. Retry to connect.");
        return;
      }
      setTicket({grant: result.grant, owner: target});
      setLive(execution || demo || (!!deviceForLive && typeof VideoDecoder !== "undefined" &&
        deviceForLive.kind === "device" && ["ios", "android"].includes(deviceForLive.platform)));
    } catch (reason) {
      if (id === attempt.current && execution) setUnavailable(true);
      else if (id === attempt.current) {
        setNeedsSetup(reason instanceof StudioError && reason.detail.code === "ios_setup_required");
        fail(reason instanceof StudioError ? reason.message :
          "Could not select device. Check the connection and retry.");
      }
    } finally {
      if (id === attempt.current) connect(false);
    }
  }

  function release(grant: string) {
    void client.POST("/selections/release", {body: {grant}, keepalive: true}).catch(() => {});
  }

  useEffect(() => {
    if (!ticket) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    const {grant} = ticket;
    async function check() {
      try {
        const result = await client.POST("/selections/status", {
          body: {grant}, signal: AbortSignal.timeout(4000),
        });
        if (!result.response.ok) throw Error();
        if (!disposed) timer = setTimeout(check, 2000);
      } catch {
        if (!disposed) disconnect();
      }
    }
    timer = setTimeout(check, 2000);
    return () => { disposed = true; clearTimeout(timer); release(grant); };
  }, [ticket]);

  // Never expose an earlier snapshot when a video stream ends.
  useEffect(() => {
    if (streaming && !sessionId) display(undefined);
  }, [streaming, sessionId]);

  function startLive() {
    setUnavailable(false);
    fail("");
    if (sessionId && !grant) void acquire(sessionId, true);
    else {
      // Let an in-flight rein read finish before iOS re-enumerates USB.
      const id = attempt.current;
      connect(true);
      void queue(async () => {
        if (id !== attempt.current) return;
        connect(false);
        setLive(true);
      });
    }
  }

  function freeze(value: boolean) {
    if (value && streaming) {
      setLive(false);
      resumeVideo.current = true;
      freezeNext.current = true;
      display(undefined);
      request();
      return;
    }
    generation.current++;
    setRefreshing(false);
    setPin(value ? shown : undefined);
    if (!value) {
      if (resumeVideo.current) setLive(true);
      resumeVideo.current = false;
      setSelection(undefined);
      setPanel(current => current === "element" ? "closed" : current);
    }
  }

  function pick(snapshot: Preview, choice: Selection) {
    generation.current++;
    setRefreshing(false);
    setPin(snapshot);
    setSelection(choice);
    setPanel("element");
  }

  async function pickPoint(snapshot: Preview, point: Point) {
    const choice = { snapshot: snapshot.id, point };
    pick(snapshot, { ...choice, resolution: "pending" });
    const revision = generation.current;
    try {
      const source = sessionId ? { session: sessionId } : { grant };
      const resolution = unwrap(await client.POST("/targets", {
        body: { ...choice, ...source }, signal: AbortSignal.timeout(5000),
      }));
      if (generation.current !== revision) return;
      setSelection(pointSelection(snapshot.id, point, resolution));
    } catch {
      if (generation.current === revision) setSelection({ ...choice, resolution: "failed" });
    }
  }

  useEffect(() => {
    const sync = () => {
      setForeground(!document.hidden);
      if (document.hidden) select(undefined);
    };
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);

  useEffect(() => {
    // A completed run may leave sensitive content on screen. Never restart
    // independent device reads until the user explicitly selects a device.
    if (sessionId) select(undefined);
    display(undefined);
    setRefreshing(false);
    setPin(undefined);
    setSelection(undefined);
    setZoom(null);
    setPanel("closed");
    setQuery("");
    fail("");
    consumed.current = manual;
  }, [owner]);

  useEffect(() => {
    if (!enabled || !owner || connecting || streaming || (!sessionId && !grant) || (frozen && consumed.current === manual)) return;
    let disposed = false;
    const revision = generation.current;
    const stale = () => disposed || revision !== generation.current;
    let timer: ReturnType<typeof setTimeout>;
    let previous: Screen | undefined;
    let unchanged = 0;
    async function read() {
      if (stale() || document.hidden) return;
      const requested = consumed.current !== manual;
      consumed.current = manual;
      const highResolution = requested && native.current;
      setRefreshing(requested || enteringPause);
      const start = performance.now();
      try {
        let next: Screen;
        if (sessionId) {
          let observed = number;
          if ((requested || enteringPause) && paused) {
            const result = unwrap(await client.POST("/sessions/{session_id}/observations", {
              params: { path: { session_id: sessionId } },
            }));
            // The SSE update schedules the read for this new observation.
            if (enteringPause && !requested && !execution.offline) return;
            observed = result.latest.observation;
          }
          if (!observed || stale()) return;
          const result = await client.GET("/sessions/{session_id}/observations/{number}/screen", {
            params: { path: { session_id: sessionId, number: observed } },
          });
          if (stale()) return;
          // A short step can finish before its observation reaches this tab.
          // Only the current number is readable. Let the event stream advance.
          if (result.response.status === 404 && !requested) {
            display(undefined);
            return;
          }
          next = unwrap(result);
        } else if (serial) {
          next = unwrap(await client.POST("/observations", {
            body: { serial, grant: grant!, detailed: requested || freezeNext.current, resolution: highResolution ? "native" : "logical" },
          }));
        } else return;
        if (stale() || document.hidden) return;
        const image = new Image();
        image.src = "data:" + next.media_type + ";base64," + next.image;
        await image.decode();
        if (stale() || document.hidden) return;
        fail("");
        const preview: Preview = { ...next, pixels: [image.naturalWidth, image.naturalHeight] };
        display(preview);
        if (requested || freezeNext.current) {
          setSelection(undefined);
          setPanel(value => value === "element" ? "closed" : value);
          if (frozen || highResolution || freezeNext.current) setPin(preview);
          freezeNext.current = false;
        }
        if (!sessionId && !frozen) {
          unchanged = sameScreen(previous, next) ? unchanged + 1 : 0;
          previous = next;
          timer = setTimeout(() => void queue(read), nextDelay(unchanged, performance.now() - start));
        }
      } catch (reason) {
        if (stale()) return;
        if (!sessionId && reason instanceof StudioError && reason.detail.code === "not_found") {
          disconnect();
          return;
        }
        if (!frozen) display(undefined);
        freezeNext.current = false;
        fail(reason instanceof StudioError ? reason.message :
          reason instanceof DOMException ? "Could not decode the screen. Refresh to retry." :
          "Could not reach Studio. Try again.");
      } finally {
        if (!stale()) setRefreshing(false);
      }
    }
    void queue(read);
    return () => { disposed = true; clearTimeout(timer); setRefreshing(false); };
  }, [enabled, connecting, streaming, grant, owner, serial, sessionId, number, paused, enteringPause, frozen, manual, queue]);

  function request(nativeImage = false) {
    generation.current++;
    native.current = nativeImage;
    fail("");
    refresh(n => n + 1);
  }

  return {
    visible, demo, lost, duplicateName, dismissFallback: () => setUnavailable(false), needsSetup, selectionGrant: grant,
    controlGrant: enabled && live && !sessionId && !frozen && !execution.active ? grant : undefined,
    attach, canvas, latest, live, streaming, connecting, unavailable, startLive, stopLive: () => { stopSource.current?.(); setLive(false); },
    canStream: !!grant || (!demo && !!session?.latest.serial),
    setVisible, device, select, screen: shown, session, error, frozen, freeze, pick, pickPoint, refreshing,
    selection: selection?.snapshot === shown?.id ? selection : undefined,
    panel, setPanel, query, setQuery, zoom, setZoom, refresh: request };
}
