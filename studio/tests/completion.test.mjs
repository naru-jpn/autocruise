import { test } from "node:test";
import assert from "node:assert/strict";
import { EditorState } from "@codemirror/state";
import { CompletionContext } from "@codemirror/autocomplete";
import { yaml } from "@codemirror/lang-yaml";
import { json } from "@codemirror/lang-json";
import { completionFor } from "../src/documents/completion.ts";

function options(doc, kind = "scenario", format = "yaml") {
  const state = EditorState.create({ doc, extensions: [format === "json" ? json() : yaml()] });
  return completionFor({ kind, format })(new CompletionContext(state, doc.length, true))?.options ?? [];
}

test("step templates follow document kind and avoid comments, input and scalar values", () => {
  const src = "name: Test\nsteps:\n  - ";
  const labels = kind => options(src,kind).map(o => o.label);
  assert.ok(labels("scenario").includes("include"));
  assert.ok(!labels("handler").includes("include"));
  assert.ok(!labels("handler").includes("vision"));
  assert.deepEqual(labels("suite"), []);
  assert.deepEqual(options(src + "tap: { id: abc"), []);
  assert.deepEqual(options(src + "tap: # comment"), []);
  assert.ok(!options(src + "type:\n      ","handler").some(o => o.label === "secret"));
  assert.ok(options(src + "tap: { i").some(o => o.apply === "id: "));
});

test("JSON keys and project manifest fields use the file's syntax", () => {
  const labels = options('{"name":"Sample","steps":[{"tap":{"i', "scenario", "json");
  assert.ok(labels.some(o => o.apply === 'id": '));
  assert.ok(!labels.some(o => o.label === "include"));
  assert.ok(options("[project]\nna","config","toml").some(o => o.apply === "name = "));
});
