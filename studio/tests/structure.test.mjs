import { test } from "node:test";
import assert from "node:assert/strict";
import { undo } from "@codemirror/commands";
import { parseOutline } from "../src/documents/outline.ts";
import { structure, verify } from "../src/documents/structure.ts";
import { DocumentSession } from "../src/documents/session.ts";

function apply(source, values, i, json = false) {
  const session = new DocumentSession({ source });
  const parse = () => parseOutline(session.state.doc.toString(), json);
  const model = parse();
  const edits = structure(model, values, i);
  assert.ok(session.edit(0, edits));
  const next = parse();
  verify(model, next, values, i);
  assert.equal(session.edit(0, edits), false);
  const result = session.source;
  undo({ state: session.state, dispatch: (t) => session.apply(t) });
  assert.equal(session.source, source);
  return result;
}
test("scenario metadata is one reversible change, preserving adjacent source", () => {
  const steps = "steps:\r\n  # Keep\r\n  - tap: { id: 'next' } # label\r\n";
  const old = "name: Demo # hello\r\nplatform: ios\r\n" + steps;
  const next = apply(old, { app: "app.test", platform: undefined, name: "Test", handlers: [] });
  assert.ok(next.endsWith(steps));
  assert.match(next, /# hello/);
});
test("replace nested conditions and include arguments in JSON and YAML", () => {
  const doc = { name: "A", steps: [{ include: "login" }, { expect: { visible: { id: "x" } } }] };
  for (const json of [true, false]) {
    const old = json
      ? JSON.stringify(doc)
      : "name: A\nsteps:\n  - include: login\n  - expect:\n      visible: { id: x }\n";
    const next = apply(old, { include: { flow: "login", with: { email: "${account}" } } }, 0, json);
    apply(next, { expect: { all: [{ visible: { id: "x" } }, { hidden: { id: "y" } }], for: "1s" } }, 1, json);
  }
});
test("switch between handler modes atomically", () => {
  const source = "name: Error\nwhen: { visible: { id: problem } }\nfail: Stop\n";
  const next = apply(source, { fail: undefined, steps: [] });
  apply(next, { steps: undefined, fail: "Abort" });
});
test("refuse to replace an annotated subtree", () => {
  const source =
    "name: A\nsteps:\n  - expect:\n      # important\n      visible: { id: x } # note\n      timeout: 2s\n";
  assert.throws(() => structure(parseOutline(source), { expect: { hidden: { id: "x" } } }, 0));
});

import { combine, replaceCondition } from "../src/documents/conditions.ts";
test("combined conditions preserve timing and review metadata only on the parent", () => {
  const first = { visible: { id: "a" }, for: "1s", timeout: "3s", review: true };
  const second = { hidden: { id: "b" } };
  const next = combine(first, second);
  assert.deepEqual(next, {
    all: [{ visible: first.visible }, second],
    for: "1s",
    timeout: "3s",
    review: true,
  });
  assert.deepEqual(replaceCondition(next, { visible: first.visible }), first);
  assert.deepEqual(combine({ any: [second] }, second), { any: [second, second] });
});

test("editing a nested value preserves annotated sibling values", () => {
  const source = "name: Demo\nvars:\n  region: 'us' # unchanged\n  account: alice\nsteps: []\n";
  assert.equal(apply(source, { vars: { region: "us", account: "bob" } }), source.replace("alice", "bob"));
});
test("new definitions stay unsaved until their first successful save", () => {
  const s = new DocumentSession({ revision: "", source: "name: A\nsteps: []" });
  assert.ok(s.dirty);
  assert.equal(s.analysis, undefined);
  s.saved({ ...s.base, revision: "v1" });
  assert.equal(s.dirty, false);
});

test("tap position edits preserve locator comments, explicit center and undo", () => {
  const tap = { id: "row", timeout: "1s" };
  for (const source of [
    "steps:\n  - tap:\n      id: 'row' # keep\n      timeout: 1s\n",
    "steps:\n  - tap: { id: 'row', timeout: 1s } # keep\n",
    JSON.stringify({ steps: [{ tap }] }),
  ]) {
    const json = source.startsWith("{");
    const center = apply(source, { tap: { ...tap, at: { x: 0.5, y: 0.5 } } }, 0, json);
    const moved = apply(center, { tap: { ...tap, at: { x: 0.097, y: 0.5 } } }, 0, json);
    if (!json) assert.match(moved, /# keep/);
    assert.equal(apply(moved, { tap }, 0, json), source);
  }
});
