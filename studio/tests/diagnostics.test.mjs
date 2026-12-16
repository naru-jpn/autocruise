import assert from "node:assert/strict";
import { test } from "node:test";
import { undo } from "@codemirror/commands";
import { DocumentSession, DocumentStore } from "../src/documents/session.ts";
import { variableEdit, nodeAt, stepOf, atFile, groupIssues } from "../src/documents/diagnostics.ts";

const path = "scenarios/search.yaml";
const issue = {
  path,
  code: "variable.undefined",
  severity: "error",
  field: ["steps", 0, "type", "text"],
  variable: "destinaton",
  replacement: "destination",
};
const source = "name: Search 🍵\nsteps:\n  - type: {into: focused, text: 'go ${destinaton}'} # keep\n";
test("a variable fix is local, undoable and bound to the analyzed snapshot", () => {
  const s = new DocumentSession({ path, format: "yaml", revision: "1", source, diagnostics: [issue] });
  const edit = variableEdit(s, issue);
  assert.equal(s.edit(0, [edit]), true);
  assert.equal(s.source, source.replace("destinaton", "destination"));
  assert.equal(variableEdit(s, issue), undefined);
  undo({ state: s.state, dispatch: (t) => s.apply(t) });
  assert.equal(s.source, source);
});
test("JSON source spans locate a nested field after a non-BMP character", () => {
  const raw = JSON.stringify({ name: "🍵", steps: [{ type: { text: "test" } }] });
  const s = new DocumentSession({ path, revision: "1", format: "json", source: raw });
  const [from, to] = nodeAt(s, issue).range;
  assert.equal(raw.slice(from, to), '"test"');
});
test("group by actual file and navigate via the original include, ignoring duplicates", () => {
  const child = { ...issue, path: "flows/login.yaml", related: [{ path, field: ["steps", 3, "include"] }] };
  assert.equal(stepOf(atFile(child, path)), 3);
  assert.equal(stepOf(atFile(child, child.path)), 0);
  assert.equal(groupIssues([child, child]).get(child.path).length, 1);
});
test("saving a definition retires stale validation and keeps unrelated results", () => {
  const store = new DocumentStore();
  const file = "flows/login.yaml";
  for (const [name, kind, dependencies] of [
    [file, "flow", []],
    [path, "scenario", [file]],
    ["other", "scenario", ["flows/other.yaml"]],
  ]) {
    store.receive({ path: name, revision: "1", kind, source, dependencies, diagnostics: [] });
  }
  const s = store.sessions.get(path);
  const request = s.request;
  store.invalidate(file);
  assert.ok(store.sessions.get("other").analysis);
  assert.ok(s.request > request);
  assert.equal(s.analysis, undefined);
});
