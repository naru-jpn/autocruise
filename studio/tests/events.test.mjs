import { test } from "node:test";
import assert from "node:assert/strict";
import { events } from "../src/api/events.ts";

test("split UTF-8, heartbeats, resets and incomplete frames", async () => {
  const wire = ': keepalive\n\nid: 4\nevent: reset\ndata: {"seq":4,"serial":"端末"}\n\nid: 5\ndata: {"seq":5}\n\ndata: {"seq":6';
  const stream = new ReadableStream({
    start(controller) {
      for (const byte of new TextEncoder().encode(wire)) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    },
  });
  const received = [];
  for await (const event of events(stream)) received.push(event);
  assert.deepEqual(received, [{seq:4, serial:"端末"}, {seq:5}]);
});
