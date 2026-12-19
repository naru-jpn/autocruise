import { useCallback, useEffect, useRef, useState } from "react";
import { client, type Schema } from "./client";
import { player, type Displayed } from "./video";

export function useLive(grant: string | undefined, stop: (expired: boolean, duplicate?: boolean) => void) {
  const stopSource = useRef<(() => void) | null>(null);
  const latest = useRef<{ frame: Displayed; time: number; snapshot?: Schema["Screen"] } | null>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  // Layout changes can replace the canvas without changing the selection.
  // A frame painted on a detached canvas must never authorize a gesture.
  const [surface, setSurface] = useState<HTMLCanvasElement | null>(null);
  const attach = useCallback((node: HTMLCanvasElement | null) => {
    canvas.current = node;
    setSurface(node);
  }, []);
  const [painted, paint] = useState<{grant: string; surface: HTMLCanvasElement}>();
  const onStop = useRef(stop);
  onStop.current = stop;
  useEffect(() => {
    if (!grant || !surface || surface !== canvas.current) return;
    const ticket = { grant, preview_id: crypto.randomUUID() };
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let video: ReturnType<typeof player> | undefined;
    let reader: ReadableStreamDefaultReader<Uint8Array> | ReadableStreamDefaultReader<string> | undefined;
    function close(release = false) {
      if (signal.aborted) return;
      void client.POST("/previews/stop", {body: { ...ticket, release }, keepalive: true}).catch(() => {});
      void reader?.cancel().catch(() => {});
      clearTimeout(timer);
      controller.abort();
      video?.close();
      latest.current = null;
      paint(undefined);
    }
    function fail(expired = false, duplicate = false) {
      if (signal.aborted) return;
      close();
      onStop.current(expired, duplicate);
    }
    async function read() {
      if (!grant || !surface || surface !== canvas.current) return;
      // Bound the whole startup, including discovery, USB verification and first paint.
      timer = setTimeout(fail, 30000);
      const response = await client.POST("/previews", {
        body: ticket,
        parseAs: "stream",
        signal,
        cache: "no-store",
      });
      if (signal.aborted) return;
      if (response.data && response.response.headers.get("content-type") === "application/x-ndjson") {
        reader = response.data.pipeThrough(new TextDecoderStream()).getReader();
        const context = surface.getContext("2d")!;
        let snapshot: Schema["Screen"] | undefined;
        let pending = "";
        while (!signal.aborted) {
          const { value, done } = await reader.read();
          if (signal.aborted) return;
          if (done) return fail();
          pending += value;
          const lines = pending.split("\n");
          pending = lines.pop()!;
          for (const line of lines) {
            const { screen, frame } = JSON.parse(line);
            if (screen) {
              snapshot = { ...screen, image: "" };
              const img = new Image();
              img.src = "data:image/jpeg;base64," + screen.image;
              await img.decode();
              if (signal.aborted) return;
              context.canvas.width = frame.width;
              context.canvas.height = frame.height;
              context.drawImage(img, 0, 0);
            }
            latest.current = { frame, time: performance.now(), snapshot };
            paint(previous => previous?.surface === surface && previous.grant === grant ? previous : {grant, surface});
            clearTimeout(timer);
            timer = setTimeout(fail, 4500);
          }
        }
        return;
      }
      if (
        !response.data ||
        response.response.headers.get("content-type") !== "application/vnd.autocruise.preview.v1"
      )
        return fail(response.response.status === 401, response.error?.error.code === "duplicate_device_name");
      let first = true;
      video = player(
        surface,
        (frame) => {
          latest.current = { frame, time: performance.now() };
          if (first) {
            first = false;
            clearTimeout(timer);
            timer = setTimeout(fail, 4500);
            paint(previous => previous?.surface === surface && previous.grant === grant ? previous : {grant, surface});
          }
        },
        fail,
        true,
      );
      reader = response.data.getReader();

      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (signal.aborted) return;
        if (done) return fail();
        video.push(value);
        // Quiet screens may send only heartbeats after the first painted frame.
        if (!first) {
          clearTimeout(timer);
          timer = setTimeout(fail, 4500);
        }
      }
    }
    stopSource.current = () => close(true);
    void read().catch(() => fail());
    return () => {
      stopSource.current = null;
      close();
    };
  }, [grant, surface]);
  return { attach, canvas, latest, stopSource, live: !!grant && grant === painted?.grant && surface === painted.surface };
}
