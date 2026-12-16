import assert from "node:assert/strict";
import { test } from "node:test";
import { undo } from "@codemirror/commands";
import { DocumentSession } from "../src/documents/session.ts";
import { parseOutline, block, listEdit, fieldEdit, paste, clipboard } from "../src/documents/outline.ts";

const sample = `# 🍵
name: 'Search'
steps:
  # The destination
  - tap: { id: 'destination' } # keep

  - type:
      into: { id: destination }
      text: "Kyoto"

  # The result
  - intent: Check results
    expect:
      visible: { id: results }
      timeout: 10s
handlers: []
`;
function apply(m, edit) {
  const s = new DocumentSession({ source: m.source, path: "x.yaml", revision: "a" });
  s.edit(0, [edit]);
  const next = parseOutline(s.source, m.json);
  undo({ state: s.state, dispatch: (t) => s.apply(t) });
  assert.equal(s.source, m.source);
  return next;
}

test("Outline preserves intent, target, arguments and timeout as separate information", () => {
  const m = parseOutline(sample);
  assert.equal(m.rows[2].primary, "Check results");
  assert.equal(m.rows[2].timeout, "10s");
  assert.match(m.rows[2].detail, /results/);
  const edit = fieldEdit(m, m.rows[0], ["tap", "id"], "user's destination");
  assert.equal(apply(m, edit).source, sample.replace("'destination'", "'user''s destination'"));
  const newText = apply(m, fieldEdit(m, m.rows[1], ["type", "text"], "京都 🍵"));
  assert.equal(newText.source, sample.replace("Kyoto", "京都 🍵"));
});

test("adding and removing optional properties round trips both mapping styles", () => {
  const m = parseOutline(sample);
  for (const [i, path, value] of [
    [0, ["tap", "timeout"], "5s"],
    [1, ["type", "timeout"], "10s"],
    [0, ["intent"], "Search"],
  ]) {
    const added = apply(m, fieldEdit(m, m.rows[i], path, value));
    const removed = apply(added, fieldEdit(added, added.rows[i], path, ""));
    assert.equal(removed.source, sample);
  }
});

test("move keeps leading and trailing comments, clipboard keeps contiguous blocks", () => {
  const m = parseOutline(sample);
  const moved = apply(m, listEdit(m, [m.rows[2], m.rows[1], m.rows[0]]));
  assert.ok(moved.source.startsWith("# 🍵\nname: 'Search'\nsteps:\n  # The result"));
  assert.ok(
    moved.source.endsWith("  # The destination\n  - tap: { id: 'destination' } # keep\nhandlers: []\n"),
  );
  const copied = paste(m, clipboard(m, [0, 2]));
  assert.deepEqual(
    copied.map((r) => r.raw),
    [m.rows[0].raw, m.rows[2].raw],
  );
  const empty = apply(m, listEdit(m, []));
  assert.equal(empty.rows.length, 0);
  assert.equal(apply(empty, listEdit(empty, [block(empty, { back: {} })])).rows[0].verb, "back");
});

test("JSON steps preserve whitespace outside edited values and convert pasted YAML", () => {
  const m = parseOutline('{"name":"🍵","steps":[{"tap":{"id":"field"}}, {"back":{}}]}', true);
  const added = apply(m, fieldEdit(m, m.rows[0], ["tap", "timeout"], "8s"));
  assert.deepEqual(JSON.parse(added.source).steps[0].tap, { id: "field", timeout: "8s" });
  const extra = paste(m, '- type: { into: focused, text: "123" }');
  assert.equal(apply(m, listEdit(m, [...m.rows, ...extra])).rows[2].primary, '"123"');
  assert.deepEqual(JSON.parse(clipboard(m, [1])), [{ back: {} }]);
});

test("generated strings are data, including braces, quotes, newlines and substitutions", () => {
  const m = parseOutline(sample);
  for (const text of [
    "true",
    "123",
    " leading ",
    "# 🍵",
    "a: b",
    "\n",
    "{ id: 2 }",
    "${name}",
    "2025-05-01",
  ]) {
    const result = apply(m, listEdit(m, [block(m, { type: { into: { id: "q" }, text } })]));
    assert.equal(result.rows[0].node.getIn(["type", "text"]), text);
  }
});

test("avoid destructive edits to aliases, ambiguous comments or invalid documents", () => {
  for (const input of [
    "steps: [{back: {}, tap: {id: x}}]",
    "steps: [",
    "steps:\n  - &s { back: {} }\n  - *s",
    "steps:\n  - back: {}\n\n  # Section\n\n  - back: {}",
    "steps:\n  - vision:\n      prompt: |\n        hello",
  ]) {
    assert.throws(() => parseOutline(input));
  }
  assert.throws(() => paste(parseOutline(sample), "name: not a list"));
});

test("first insertion into an empty YAML list uses block notation", () => {
  for (const src of ["steps: []", "steps:\n  []"]) {
    const m = parseOutline(src);
    assert.equal(apply(m, listEdit(m, [block(m, { back: {} })])).source, "steps:\n  - back: {}");
  }
});
