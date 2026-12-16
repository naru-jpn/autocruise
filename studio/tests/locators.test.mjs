import { test } from "node:test";
import assert from "node:assert/strict";
import { actionsFor, count, locatorView, pickedTarget, reason } from "../src/app/locatorView.ts";

const ambiguous = { target: { id: "row" }, total: 2, matches: [7, 4] };
const unique = { target: { id: "row", role: "tap" }, total: 1, matches: [4], recommended: true };
const position = { target: { id: "row", index: 0 }, total: 2, matches: [4] };

test("previewing all matches preserves the recommendation and ignores stale previews", () => {
  const view = locatorView([ambiguous, unique], ambiguous);
  assert.equal(view.primary, unique);
  assert.equal(view.recommended, unique);
  assert.deepEqual(view.matches, [7, 4]);
  assert.equal(locatorView([{ ...ambiguous }], ambiguous).matches, undefined);
  assert.equal(count(ambiguous), "2 matches");
  assert.match(reason(ambiguous), /Too broad/);
  assert.match(reason(unique), /role/);
});

test("index zero is a fallback, never a shortcut recommendation", () => {
  const view = locatorView([ambiguous, position], position);
  assert.equal(view.primary, position);
  assert.equal(view.recommended, undefined);
  assert.deepEqual(view.matches, [4]);
  assert.equal(count(position), "1 of 2");
  assert.match(reason(position), /order/);
  assert.equal(locatorView([]).primary, undefined);
});

test("explain observed ID and text equality without inferring stability", () => {
  const id = { target: { id: "Search" }, recommended: true, total: 1 };
  assert.match(reason(id, "Search"), /matches the displayed text/);
  assert.doesNotMatch(reason(id, "Search now"), /displayed text/);
});

test("offer interactions only for a single enabled match on the selected element", () => {
  const item = { index: 4 };
  assert.deepEqual(actionsFor(unique, item), ["tap", "expect", "type"]);
  assert.deepEqual(actionsFor(position, item), ["tap", "expect", "type"]);
  assert.deepEqual(actionsFor(ambiguous, item), ["expect"]);
  assert.deepEqual(actionsFor(unique, { ...item, disabled: true }), ["expect"]);
  assert.deepEqual(actionsFor(unique, { index: 7 }), []);
});

test("picked targets retain compound constraints and index zero without missing fields", () => {
  assert.deepEqual(pickedTarget(unique), unique.target);
  assert.deepEqual(pickedTarget({target: {...position.target, text: null, role: undefined}}), position.target);
});
