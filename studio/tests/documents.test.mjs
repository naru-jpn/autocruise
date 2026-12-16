import { test } from "node:test";
import assert from "node:assert/strict";
import { undo, redo } from "@codemirror/commands";
import { yamlLanguage } from "@codemirror/lang-yaml";
import { jsonLanguage } from "@codemirror/lang-json";
import { DocumentSession, DocumentStore, location } from "../src/documents/session.ts";

const doc = { path: "a.yaml", source: "# 🍵\r\nname: '日本'\r\nsteps:\r\n  - tap: { id: profile } # keep", revision: "1" };
function run(session, command) {
  assert.ok(command({state:session.state, dispatch: tr => session.apply(tr)}));
}

test("structured and direct edits use one history and preserve surrounding text", () => {
  const s = new DocumentSession(doc);
  const pos = s.state.doc.toString().indexOf("profile");
  const n = yamlLanguage.parser.parse(s.state.doc.toString()).resolveInner(pos+1);
  assert.equal(n.name, "Literal");
  assert.ok(s.edit(0, [{from:n.from,to:n.to,insert:"account"}]));
  assert.equal(s.source,doc.source.replace("profile","account"));
  assert.equal(s.edit(0, [{from:0,to:1,insert:"x"}]),false);
  s.apply(s.state.update({changes:{from:0,insert:"# note\n"}}));
  assert.ok(s.source.startsWith("# note\r\n"));
  run(s,undo);
  run(s,undo);
  assert.equal(s.source,doc.source);
  assert.equal(s.dirty,false);
  run(s,redo);
  assert.equal(s.source,doc.source.replace("profile","account"));
  assert.deepEqual(location(s.state,1,4),{from:4,to:4});
  assert.deepEqual(location(s.state,1,3),{from:2,to:4});
});

test("mixed line breaks and final newline survive grouped changes, undo and redo",()=>{
  const source="a\r\nb\nc\rd\n";
  const s=new DocumentSession({...doc,source});
  s.edit(0,[{from:0,to:3,insert:"y\nx"},{from:5,to:6,insert:""}]);
  assert.equal(s.source,"y\r\nx\ncd\n");
  run(s,undo);
  assert.equal(s.source,source);
  run(s,redo);
  assert.equal(s.source,"y\r\nx\ncd\n");
});

test("save completes against its submitted baseline even with another draft open",()=>{
  const store=new DocumentStore();
  store.receive(doc);
  const a=store.sessions.get(doc.path);
  a.edit(0,[{from:0,to:0,insert:"# edit\n"}]);
  const submitted={...doc,source:a.source,revision:"2"};
  a.edit(1,[{from:0,to:0,insert:"# later\n"}]);
  store.receive({...doc,path:"b.yaml"});
  a.saved(submitted);
  assert.equal(a.draft.revision,"2");
  assert.deepEqual([...store.dirtyPaths],["a.yaml"]);
  store.receive({...doc,revision:"3"});
  assert.equal(a.conflict.revision,"3");
  run(a,undo);
  assert.equal(a.source,submitted.source);
  assert.equal(a.dirty,false);
  run(a,undo);
  assert.equal(a.dirty,true);
});

test("JSON syntax offsets follow UTF-16 after emoji",()=>{
  const source='{"name":"🍵", "steps":[{"tap":{"id":"プロフィール"}}]}';
  const s=new DocumentSession({...doc,source});
  const n=jsonLanguage.parser.parse(source).resolveInner(source.indexOf("プロ"));
  s.edit(0,[{from:n.from,to:n.to,insert:'"profile"'}]);
  assert.equal(s.source,source.replace("プロフィール","profile"));
});

test("grouped typing restores mixed breaks and invalidates in-flight analysis", () => {
  const source = "a\r\nb\nc\rd\n";
  const s = new DocumentSession({...doc, source});
  const request = s.request;
  s.checking = true;
  for (const from of [1,2]) s.apply(s.state.update({ changes: { from, insert: "\n" }, userEvent: "input.type" }));
  assert.notEqual(request, s.request);
  assert.equal(s.checking, false);
  assert.equal(s.analysis, undefined);
  run(s, undo);
  assert.equal(s.source, source);
  run(s, redo);
  assert.equal(s.source, "a\r\n\r\n\r\nb\nc\rd\n");
});

test("external changes replace clean sessions and preserve unsaved sessions",()=>{
  const store = new DocumentStore();
  store.receive(doc);
  const next = {...doc, revision: "2", source: "name: changed"};
  store.receive(next);
  const session = store.sessions.get(doc.path);
  assert.equal(session.source, next.source);
  session.edit(0,[{from:0,to:0,insert:"# local\n"}]);
  store.receive(doc);
  assert.equal(session.conflict, doc);
  assert.equal(session.source, "# local\nname: changed");
  store.receive(doc, [], true);
  assert.equal(store.dirtyPaths.size, 0);
  assert.equal(store.sessions.get(doc.path).source, doc.source);
});
