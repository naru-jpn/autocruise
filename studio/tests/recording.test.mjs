import { same, closeForReview, iosReviewMatch } from "../src/recording/pixels.ts";
import { test } from "node:test";
import assert from "node:assert/strict";
import { undo, redo } from "@codemirror/commands";
import { DocumentSession } from "../src/documents/session.ts";
import { insert, outline } from "../src/recording/document.ts";

const original = "# sample\r\nname: Demo\r\nsteps:\r\n  - tap: { id: start } # keep\r\n  - scroll: down\r\n";
function history(doc, command) {
  assert.ok(command({ state: doc.state, dispatch: (tr) => doc.apply(tr) }));
}

test("out of order reviews preserve gaps and existing steps with one undo per change", () => {
  const doc = new DocumentSession({ source: original, revision: "disk" });
  doc.record(
    [],
    [
      { at: 1, key: "first" },
      { at: 1, key: "second" },
      { at: 2, key: "last" },
    ],
  );
  assert.equal(doc.dirty, true);
  assert.equal(doc.edit(doc.version, []), false);
  insert(doc, 1, { expect: { visible: { id: "after" } } });
  insert(doc, 1, { tap: { id: "two" } }, doc.pending[1]);
  assert.deepEqual(
    doc.pending.map((x) => x.at),
    [1, 4],
  );
  insert(doc, 1, { tap: { id: "one" } }, doc.pending[0]);
  insert(doc, 5, { tap: { id: "end" } }, doc.pending[0]);
  assert.deepEqual(
    outline(doc).rows.map((x) => x.primary),
    ["id: start", "id: one", "id: two", "Visible · id: after", "Down", "id: end"],
  );
  assert.match(doc.source, /# keep\r\n/);
  for (let i = 0; i < 5; i++) history(doc, undo);
  assert.equal(doc.source, original);
  assert.equal(doc.dirty, false);
  history(doc, redo);
  assert.equal(doc.pending.length, 3);
  history(doc, redo);
  assert.equal(outline(doc).rows.length, 3);
});

test("Properties follows recorded and reviewed steps across undo and redo", () => {
  const doc = new DocumentSession({ source: original, revision: "disk" });
  const current = () => {
    const head = doc.state.selection.main.head;
    return outline(doc).rows.find((row) => row.from <= head && head <= row.to)?.primary;
  };
  insert(doc, 2, { tap: { id: "added" } });
  assert.equal(current(), "id: added");
  doc.record([], [{ at: 1, key: "pending" }]);
  insert(doc, 1, { tap: { id: "reviewed" } }, doc.pending[0]);
  assert.equal(current(), "id: reviewed");
  history(doc, undo);
  assert.equal(current(), "id: added");
  history(doc, redo);
  assert.equal(current(), "id: reviewed");
});

test("pending-only undo and discard never introduce placeholders", () => {
  const doc = new DocumentSession({ source: original, revision: "disk" });
  doc.record([], [{ at: 1, key: "tap" }]);
  doc.record([], []);
  history(doc, undo);
  assert.equal(doc.pending.length, 1);
  assert.equal(doc.source, original);
  history(doc, redo);
  assert.equal(doc.dirty, false);
});

test("empty YAML and JSON accept recorded gestures", () => {
  for (const format of ["yaml", "json"]) {
    const doc = new DocumentSession({
      format,
      source: format === "yaml" ? "name: Test\nsteps: []\n" : '{"name":"Test","steps":[]}',
      revision: "disk",
    });
    insert(doc, 0, { swipe: { from: { x: 0.8, y: 0.5 }, to: { x: 0.2, y: 0.5 }, duration: "300ms" } });
    assert.equal(outline(doc).rows[0].verb, "swipe");
    if (format === "json") assert.equal(JSON.parse(doc.source).steps[0].swipe.to.x, 0.2);
  }
});

test("sparse codec differences allow review only, overlays invalidate the match", () => {
  const a = new Uint8ClampedArray(64 * 112 * 4);
  const b = a.slice();
  for (let i = 0; i < 48; i++) b[4 * i] = 100;
  assert.equal(same(a, b), false);
  assert.equal(closeForReview(a, b), true);
  b[0] = 255;
  assert.equal(closeForReview(a, b), false);
  b.fill(100, 0, 800);
  assert.equal(closeForReview(a, b), false);
});

test("iOS presentation clock differences only qualify for manual review", () => {
  const a = new Uint8ClampedArray(64 * 112 * 4);
  const b = a.slice();
  b.fill(255, 0, 64 * 4);
  assert.equal(same(a, b), false);
  assert.equal(closeForReview(a, b), false);
  assert.equal(iosReviewMatch(a, b), true);
  b[64 * 8 * 4] = 255;
  assert.equal(iosReviewMatch(a, b), false);
});
