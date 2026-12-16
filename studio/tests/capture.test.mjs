import { test } from "node:test";
import assert from "node:assert/strict";
import { captureQueue, nextDelay, sameScreen } from "../src/api/capture.ts";

test("slow down on unchanged frames and leave room for slow reads", () => {
  assert.equal(nextDelay(0, 300), 200);
  assert.equal(nextDelay(2, 300), 700);
  assert.equal(nextDelay(5, 300), 1700);
  assert.equal(nextDelay(0, 800), 75);
  const screen = { image: "abc", elements: [{id:"one"}] };
  assert.ok(sameScreen(screen, { ...screen, id: "different" }));
  assert.ok(!sameScreen(screen, { ...screen, elements: [] }));
  assert.ok(!sameScreen(screen, { ...screen, image: "xyz" }));
});

test("a refresh waits for an outstanding request even when it fails", async () => {
  const queue = captureQueue();
  const order = [];
  const first = queue(async () => {
    order.push("started");
    await Promise.resolve();
    order.push("ended");
    throw new Error("unavailable");
  });
  const second = queue(async () => { order.push("refreshed"); });
  await assert.rejects(first);
  await second;
  assert.deepEqual(order, ["started", "ended", "refreshed"]);
});
