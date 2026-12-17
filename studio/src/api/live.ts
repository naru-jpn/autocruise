import { useEffect, useRef, useState } from "react";
import { client, type Schema } from "./client";
import { player, type Displayed } from "./video";

export function useLive(grant: string | undefined, stop: (expired: boolean) => void) {
  const latest = useRef<{ frame: Displayed; time: number; snapshot?: Schema["Screen"] } | null>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [painted, paint] = useState<string>();
  const onStop = useRef(stop);
  onStop.current = stop;
  useEffect(() => {
    if (!grant || !canvas.current) return;
    const ticket = { grant, preview_id: crypto.randomUUID() };
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let video: ReturnType<typeof player> | undefined;
    let reader: ReadableStreamDefaultReader<Uint8Array> | ReadableStreamDefaultReader<string> | undefined;
    function close() {
      if (signal.aborted) return;
      void client.POST("/previews/stop", {body: ticket, keepalive: true}).catch(() => {});
      void reader?.cancel().catch(() => {});
      clearTimeout(timer);
      controller.abort();
      video?.close();
      latest.current = null;
      paint(undefined);
    }
    function fail(expired = false) {
      if (signal.aborted) return;
      close();
      onStop.current(expired);
    }
    async function read() {
      if (!grant || !canvas.current) return;
      // Two iOS discovery attempts may each wait up to twelve seconds.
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
        const context = canvas.current.getContext("2d")!;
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
            paint(grant);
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
        return fail(response.response.status === 401);
      let first = true;
      video = player(
        canvas.current,
        (frame) => {
          latest.current = { frame, time: performance.now() };
          if (first) {
            first = false;
            paint(grant);
          }
        },
        fail,
        true,
      );
      reader = response.data.getReader();
      const start = performance.now();
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (signal.aborted) return;
        if (done) return fail();
        clearTimeout(timer);
        timer = setTimeout(fail, 4500);
        video.push(value);
        if (first && performance.now() - start > 8000) return fail();
      }
    }
    void read().catch(() => fail());
    return close;
  }, [grant]);
  return { canvas, latest, live: !!grant && grant === painted };
}
