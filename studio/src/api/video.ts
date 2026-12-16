// HTTP chunks may split the length prefix or contain several access units.
export function records(accept: (record: Uint8Array) => void) {
  const header = new Uint8Array(4);
  let buffer = header;
  let offset = 0;
  return (chunk: Uint8Array) => {
    while (chunk.length) {
      const count = Math.min(buffer.length - offset, chunk.length);
      buffer.set(chunk.subarray(0, count), offset);
      offset += count;
      chunk = chunk.subarray(count);
      if (offset !== buffer.length) continue;
      offset = 0;
      if (buffer === header) {
        const length = new DataView(header.buffer).getUint32(0);
        if (!length || length > 8 * 1024 * 1024 + 33) throw Error("Invalid record size");
        buffer = new Uint8Array(length);
      } else {
        accept(buffer);
        buffer = header;
      }
    }
  };
}

export function codec(config: Uint8Array) {
  const i = config.findIndex((b, i) => i >= 3 && config[i-1] === 1 &&
    config[i-2] === 0 && config[i-3] === 0 && (b & 31) === 7);
  if (i < 0 || i + 4 > config.length) throw Error("Missing SPS");
  return "avc1." + Array.from(config.slice(i+1, i+4), b => b.toString(16).padStart(2, "0")).join("");
}

export type Displayed = { stream: string; config: number; packet: number; width: number; height: number };

export function player(canvas: HTMLCanvasElement, ready: (frame: Displayed) => void,
  failed: (expired: boolean) => void, trackPackets = false) {
  let stream = "";
  let revision = 0;
  let ordinal = 0;
  const context = canvas.getContext("2d");
  if (!context) throw Error("Canvas unavailable");
  let decoder: VideoDecoder | undefined;
  let config: Uint8Array | undefined;
  let latest: VideoFrame | undefined;
  let raf = 0;
  let closed = false;
  let identity: Uint8Array | undefined;
  function reset() {
    cancelAnimationFrame(raf);
    raf = 0;
    latest?.close();
    latest = undefined;
    if (decoder?.state !== "closed") decoder?.close();
    decoder = undefined;
  }
  function draw() {
    raf = 0;
    const frame = latest;
    latest = undefined;
    if (!frame) return;
    try {
      if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
        canvas.width = frame.displayWidth;
        canvas.height = frame.displayHeight;
      }
      context!.drawImage(frame, 0, 0);
      ready({ stream, config: revision, packet: frame.timestamp,
        width: frame.displayWidth, height: frame.displayHeight });
    } catch {
      failed(false);
    } finally {
      frame.close();
    }
  }
  const push = records(bytes => {
    if (closed) return;
    const type = bytes[0];
    if (type === 3 && bytes.length === 1) return;
    if (type === 4) return failed(bytes[1] === 2);
    if (type === 0) {
      if (bytes.length <= 33 || identity?.some((b,i) => b !== bytes[i+1])) throw Error("Invalid generation");
      identity = bytes.slice(1, 25);
      stream = Array.from(bytes.subarray(9, 25), b => b.toString(16).padStart(2, "0")).join("");
      revision++;
      reset();
      config = bytes.subarray(33);
      return;
    }
    if (!config || (type !== 1 && type !== 2) || bytes.length <= 9) throw Error("Invalid packet");
    ordinal++;
    if (decoder && decoder.decodeQueueSize >= 6) reset();
    if (!decoder) {
      if (type !== 1) return;
      const current: VideoDecoder = new VideoDecoder({
        output(frame) {
          if (closed || current !== decoder) return frame.close();
          latest?.close();
          latest = frame;
          if (!raf) raf = requestAnimationFrame(draw);
        },
        error() { if (current === decoder && !closed) failed(false); },
      });
      decoder = current;
      decoder.configure({codec: codec(config), optimizeForLatency: true});
    }
    const payload = bytes.subarray(9);
    const data = new Uint8Array(payload.length + (type === 1 ? config.length : 0));
    if (type === 1) data.set(config);
    data.set(payload, data.length - payload.length);
    decoder.decode(new EncodedVideoChunk({
      type: type === 1 ? "key" : "delta", data,
      // Live draws on arrival. Carry the packet number through WebCodecs, including dropped frames.
      timestamp: trackPackets ? ordinal : Number(new DataView(bytes.buffer, bytes.byteOffset).getBigInt64(1)),
    }));
  });
  return { push, close() { closed = true; reset(); canvas.width = 0; } };
}
