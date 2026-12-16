import assert from "node:assert/strict";
import test from "node:test";
import { executionIndex, stepStatus } from "../src/app/progress.ts";

const paused = { state: "paused", parent_index: 2, completed_steps: 2, recovered_steps: [0] };
test("a pause follows the completed authored step, including before setup", () => {
  assert.equal(executionIndex({ ...paused, parent_index: 0, completed_steps: 0 }), -1);
  assert.equal(executionIndex(paused), 1);
  assert.deepEqual(
    [0, 1, 2].map((i) => stepStatus(paused, i)),
    ["Recovered", "Passed", "Not run"],
  );
});
test("a failed step never counts as completed or recovered", () => {
  const running = { ...paused, state: "running" };
  assert.equal(stepStatus(running, 2), "Running");
  const failed = { ...running, state: "completed", failed_step: 2, recovered_steps: [0, 2] };
  assert.equal(executionIndex(failed), 2);
  assert.deepEqual(
    [0, 1, 2, 3].map((i) => stepStatus(failed, i)),
    ["Recovered", "Passed", "Failed", "Not run"],
  );
});
