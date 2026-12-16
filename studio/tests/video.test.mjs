import test from "node:test";
import assert from "node:assert/strict";
import { records, codec, player } from "../src/api/video.ts";

function record(...bytes) {
  const out = new Uint8Array(bytes.length + 4);
  new DataView(out.buffer).setUint32(0, bytes.length);
  out.set(bytes, 4);
  return out;
}

test("all chunk boundaries preserve record order and contents", () => {
  const data = Uint8Array.of(...record(3), ...record(1, 2, 3), ...record(4, 2));
  for (let i = 0; i <= data.length; i++) {
    const seen = [];
    const push = records(r => seen.push([...r]));
    push(data.subarray(0, i));
    push(data.subarray(i));
    assert.deepEqual(seen, [[3], [1, 2, 3], [4, 2]]);
  }
  assert.throws(() => records(() => {})(new Uint8Array(4)));
  assert.throws(() => records(() => {})(Uint8Array.of(1, 0, 0, 0)));
});

test("extract SPS profile and reject truncated headers", () => {
  assert.equal(codec(Uint8Array.of(0,0,0,1,103,100,0,31)), "avc1.64001f");
  assert.throws(() => codec(Uint8Array.of(0,0,1,103,100)));
});

test("decoder pressure skips dependencies and closes stale frames", () => {
  const decoders = [], chunks = [];
  globalThis.cancelAnimationFrame = () => {};
  globalThis.requestAnimationFrame = () => 1;
  globalThis.VideoDecoder = class {
    constructor(callbacks) { this.callbacks = callbacks; decoders.push(this); }
    configure() {}
    close() { this.state = "closed"; }
    decode(chunk) { chunks.push(chunk); }
  };
  globalThis.EncodedVideoChunk = class { constructor(init) { Object.assign(this, init); } };
  try {
    const p = player({getContext: () => ({})}, assert.fail, assert.fail);
    const config = record(0,...new Uint8Array(32),0,0,1,103,100,0,31);
    const key = record(1,...new Uint8Array(8).fill(255),5);
    const delta = record(2,...new Uint8Array(8),6);
    p.push(config);
    p.push(key);
    assert.equal(chunks[0].timestamp, -1);
    assert.equal(chunks[0].data.length, 8);
    let closed = 0;
    const frame = {close: () => ++closed};
    decoders[0].callbacks.output(frame);
    decoders[0].callbacks.output(frame);
    assert.equal(closed, 1);
    decoders[0].decodeQueueSize = 6;
    p.push(delta);
    p.push(delta);
    assert.equal(closed, 2);
    assert.equal(chunks.length, 1);
    p.push(key);
    assert.equal(decoders.length, 2);
    decoders[0].callbacks.output(frame);
    assert.equal(closed, 3);
    config[13]++;
    assert.throws(() => p.push(config));
    p.close();
    assert.equal(decoders[1].state, "closed");
  } finally {
    for (const name of ["cancelAnimationFrame", "requestAnimationFrame", "VideoDecoder", "EncodedVideoChunk"])
      delete globalThis[name];
  }
});

test("Control refers to the painted packet even across skipped frames and heartbeats", () => {
  const drawn = [];
  let draw, output;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.requestAnimationFrame = fn => { draw = fn; return 1; };
  globalThis.VideoDecoder = class {
    constructor(callbacks) { output = callbacks.output; }
    configure() {}
    close() {}
    decode(chunk) {
      output({ timestamp: chunk.timestamp, displayWidth: 720, displayHeight: 1520, close() {} });
    }
  };
  globalThis.EncodedVideoChunk = class { constructor(init) { Object.assign(this, init); } };
  try {
    const p = player({ getContext: () => ({ drawImage() {} }) }, frame => drawn.push(frame), assert.fail, true);
    const config = record(0,...new Uint8Array(8),...new Uint8Array(16).fill(255),...new Uint8Array(8),0,0,1,103,100,0,31);
    const key = record(1,...new Uint8Array(8),5);
    const delta = record(2,...new Uint8Array(8),6);
    p.push(config);
    p.push(delta);
    p.push(key);
    p.push(record(3));
    p.push(delta);
    assert.equal(drawn.length, 0);
    draw();
    assert.deepEqual(drawn[0], {stream:"f".repeat(32),config:1,packet:3,width:720,height:1520});
    p.push(config);
    p.push(key);
    draw();
    assert.equal(drawn[1].packet,4);
    assert.equal(drawn[1].config,2);
    p.close();
  } finally {
    for (const name of ["cancelAnimationFrame", "requestAnimationFrame", "VideoDecoder", "EncodedVideoChunk"])
      delete globalThis[name];
  }
});
