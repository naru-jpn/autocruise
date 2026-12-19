import type {Admission,Prepare} from "../recording/recorder";
import { useLayoutEffect, useRef, useState } from "react";
import { client, StudioError, unwrap, type Schema } from "../api/client";
import type { useInspector } from "../api/inspector";
import { fit, position, press, wheelBuffer, type Gesture } from "./gestures";

type State = ReturnType<typeof useInspector>;
type Display = Schema["Display"];
type Mark = { x: number; y: number; end?: { x: number; y: number } };
type Request = { grant: string; reviewed: boolean };
const uncertain = "We couldn’t confirm the last input. Check the device. It won’t be sent again.";

function release(control: string) {
  void client.POST("/controls/release", { body: { control }, keepalive: true }).catch(() => {});
}

export function useControl(state: State, record:Prepare, blocked:boolean) {
  const hooks=useRef({record,blocked});
  hooks.current={record,blocked};
  const { canvas, latest, controlGrant, live, unavailable } = state;
  const [request, set] = useState<Request>();
  const [message, report] = useState("");
  const [warning, warn] = useState("");
  const [review, prompt] = useState(false);
  const [mark, show] = useState<Mark>();
  const [active, activate] = useState(false);
  const wanted = !!request && request.grant === controlGrant;

  function stop() {
    set(undefined);
    report("");
  }
  function begin(reviewed = false) {
    if (!controlGrant || wanted || (review && !reviewed)) return;
    warn("");
    prompt(false);
    set({grant: controlGrant, reviewed});

  }
  useLayoutEffect(() => {
    stop();
    warn("");
    prompt(false);
  }, [controlGrant]);

  useLayoutEffect(() => {
    if (!request || !wanted) return;
    if (unavailable) { stop(); return; }
    if (!live || !canvas.current) return;
    const screen = canvas.current;
    const first = latest.current?.frame;
    if (!first) { stop(); return; }
    const signal = new AbortController();
    const opts = { signal: signal.signal };
    let key = "";
    let disposed = false;
    let width=0,height=0;
    let sequence = 0;
    let waiting = 0;
    let sending: Gesture["kind"] | undefined;
    const wheel = wheelBuffer();
    let wheelTimer = 0, markerTimer = 0, busyTimer = 0;
    let pointer: { id: number; area: ReturnType<typeof fit>; mark: Mark; gesture: ReturnType<typeof press> } | undefined;

    function cancel() {
      window.clearTimeout(wheelTimer);
      wheelTimer = 0;
      wheel.clear();
      pointer = undefined;
      show(undefined);
    }
    function end(reason: string, unknown = false) {
      if (disposed) return;
      stop();
      warn(reason);
      prompt(unknown);
      dispose();
    }
    function dispose() {
      if (disposed) return;
      disposed = true;
      signal.abort();
      cancel();
      window.clearInterval(timer);
      window.clearTimeout(markerTimer);
      window.clearTimeout(busyTimer);
      activate(false);
      if (key) release(key);
    }
    function current(): Display | undefined {
      const last = latest.current;
      if (disposed || document.hidden || screen !== canvas.current || !screen.isConnected || !last || !first || last.frame.stream !== first.stream ||
          last.frame.config !== first.config || performance.now() - last.time > 1500) return;
      return last.frame;
    }
    function ready() {
      const frame = current();
      if (!frame) {
        end("Live video changed or stopped. Check the screen and enable Control again.");
        return;
      }
      if (hooks.current.blocked || !key || sending || frame.packet <= waiting) return;
      return frame;
    }
    function busy() {
      report(!key ? "Enabling control…" : "Input not sent. Waiting for the device…");
    }
    async function send(gesture: Gesture, frame: Display) {
      let admission:Admission|undefined;
      try {admission=hooks.current.record(gesture,frame,width,height)}
      catch {return end("Input not sent. Check the recording.")}
      sending = gesture.kind;
      waiting = frame.packet;
      report("Sending input…");
      busyTimer = window.setTimeout(() => report("Waiting for the device…"), 600);
      try {
        const result = await client.POST("/controls/input", {
          body: { control: key, frame, gesture, recording: admission?.recording, sequence: ++sequence },
          signal: AbortSignal.timeout(7000),
        });
        if (!result.response.ok) {
          const detail = result.error?.error;
          const unknown = !detail || detail.code === "input_unknown" || (result.response.status >= 500 && detail.code !== "storage_error");
          admission?.finish(unknown?"unknown":"rejected");
          return end(unknown ? uncertain : detail.code === "stale_frame" ?
            "Input not sent. Check the latest screen and choose Control again." : detail.message, unknown);
        }
        if(admission?.waitForDemo) await admission.waitForDemo;
        admission?.finish("sent");
        if(disposed)return;
        waiting = Math.max(waiting, Number(result.response.headers.get("X-Control-Through")));
        sending = undefined;
        window.clearTimeout(busyTimer);
        report("Input sent. Waiting for a new frame…");
      } catch {
        admission?.finish("unknown");
        end(uncertain, true);
      }
    }
    function area(frame: Display) { return fit(screen.getBoundingClientRect(), frame); }
    function local(e: PointerEvent) {
      const rect = screen.getBoundingClientRect();
      return { x: e.clientX - rect.left, y: e.clientY - rect.top };
    }
    function move(e: PointerEvent) {
      if (!pointer || pointer.id !== e.pointerId) return;
      const frame = current();
      if (!frame) return cancel();
      const now = area(frame), old = pointer.area;
      if (old.width !== now.width || old.height !== now.height || old.left !== now.left || old.top !== now.top)
        return cancel();
      const point = position(e, old);
      if (!point) return cancel();
      if (pointer.gesture.move(point)) show({ ...pointer.mark, end: local(e) });
    }
    screen.addEventListener("pointerdown", e => {
      if (!e.isPrimary || pointer || e.button !== 0) return cancel();
      const frame = ready();
      if (!frame) { if (!disposed) busy(); return; }
      const box = area(frame), start = position(e, box);
      if (!start) return;
      cancel();
      window.clearTimeout(markerTimer);
      screen.setPointerCapture(e.pointerId);
      pointer = { id: e.pointerId, area: box, mark: local(e), gesture: press(box, start, e.timeStamp) };
      show(pointer.mark);
    }, opts);
    screen.addEventListener("pointermove", move, opts);
    screen.addEventListener("pointercancel", cancel, opts);
    screen.addEventListener("lostpointercapture", () => { if (pointer) cancel(); }, opts);
    screen.addEventListener("pointerup", e => {
      move(e);
      if (!pointer || pointer.id !== e.pointerId) return;
      const gesture = pointer.gesture.finish(position(e, pointer.area), e.timeStamp);
      pointer = undefined;
      const frame = ready();
      if (!gesture || !frame) return cancel();
      markerTimer = window.setTimeout(() => show(undefined), 150);
      void send(gesture, frame);
    }, opts);
    function flush() {
      wheelTimer = 0;
      if (disposed) return;
      const frame = ready();
      if (!frame) {
        if (!disposed) wheelTimer = window.setTimeout(flush, 35);
        return;
      }
      const gesture = wheel.take(performance.now());
      if (gesture) void send(gesture, frame);
    }
    screen.addEventListener("wheel", e => {
      if (e.ctrlKey || e.metaKey) return wheel.clear();
      const frame = current();
      if (!frame || !key || pointer || (sending && sending !== "wheel")) return wheel.clear();
      const box = area(frame), start = position(e, box);
      if (!start) return wheel.clear();
      e.preventDefault();
      wheel.push(start, e.deltaX, e.deltaY, e.deltaMode, box, performance.now());
      if (!wheelTimer) wheelTimer = window.setTimeout(flush, 65);
    }, { ...opts, passive: false });
    screen.addEventListener("pointerleave", () => { if (!pointer) wheel.clear(); }, opts);
    window.addEventListener("blur", cancel, opts);
    window.addEventListener("resize", cancel, opts);
    window.addEventListener("keydown", e => { if (e.key === "Escape") end(""); }, opts);
    const timer = window.setInterval(() => {
      if (!current()) return end("Live video changed or stopped. Check the screen and enable Control again.");
      if (ready()) report("");
    }, 200);
    async function acquire(frame: Display, request: Request, retry = true): Promise<void> {
      const preparing = window.setTimeout(() => {
        if (!disposed) report("Waiting for the device agent… Esc to cancel");
      }, 1500);
      try {
        const acquired = await client.POST("/controls", {
          body: { ...request, frame }, signal: AbortSignal.timeout(200000),
        });
        // A cold iOS agent can outlive the original frame. Only an explicit
        // refusal to grant control may be retried, never a gesture.
        if (retry && !disposed && acquired.error?.error.code === "stale_frame") {
          const next = current();
          if (next && next.packet > frame.packet) return acquire(next, request, false);
        }
        const result=unwrap(acquired);
        width=Number(acquired.response.headers.get("X-Control-Width"));
        height=Number(acquired.response.headers.get("X-Control-Height"));
        if (disposed) return release(result.control);
        key = result.control;
        activate(true);
        report("");
      } catch (e) {
        const unknown = e instanceof StudioError && e.detail.code === "input_unknown";
        end(unknown ? uncertain : e instanceof StudioError ? e.message :
          "Control is off. Unlock the device and choose Control again.", unknown);
      } finally {
        window.clearTimeout(preparing);
      }
    }
    void acquire(first, request);
    return dispose;
  }, [request, wanted, live, canvas, latest, unavailable]);

  return { wanted, active, begin, stop, mark, message, warning, review };
}
