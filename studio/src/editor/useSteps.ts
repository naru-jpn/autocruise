import { structure, verify, type Mapping } from "../documents/structure";
import { useEffect, useMemo } from "react";
import { redo, undo } from "@codemirror/commands";
import { EditorView } from "@codemirror/view";
import type { Transaction } from "@codemirror/state";
import { client, unwrap } from "../api/client";
import type { useDocuments } from "../api/documents";
import type { DocumentSession, Edit } from "../documents/session";
import { fieldEdit, listEdit, parseOutline, paste, type Block, type Outline } from "../documents/outline";

class View {
  source = false;
  selected: number[] = [];
  anchor = 0;
  insertion?: number;
  scroll = 0;
  error = "";
  version = -1;
  model?: Outline;
  reason = "";
  session: DocumentSession;
  constructor(session: DocumentSession) {
    this.session = session;
    this.source = !["scenario", "flow", "handler"].includes(session.base.kind);
  }
  analyze() {
    if (this.version === this.session.version) return;
    this.version = this.session.version;
    this.model = undefined;
    this.reason = "";
    try {
      this.model = parseOutline(this.session.state.doc.toString(), this.session.base.format === "json");
    } catch (e) {
      this.reason = e instanceof Error ? e.message : "Open Source to continue editing.";
      this.source = true;
    }
    this.insertion = undefined;
    this.followCursor();
  }
  followCursor() {
    const head = this.session.state.selection.main.head;
    const i = this.model?.rows.findIndex((row) => row.from <= head && row.to >= head) ?? -1;
    this.selected = i < 0 ? [] : [i];
    this.anchor = Math.max(0, i);
  }
}
const views = new WeakMap<DocumentSession, View>();
export type Steps = NonNullable<ReturnType<typeof useSteps>>;

export function useSteps({ session, store }: ReturnType<typeof useDocuments>) {
  const view = useMemo(() => {
    if (!session) return;
    let result = views.get(session);
    if (!result) {
      result = new View(session);
      views.set(session, result);
    }
    return result;
  }, [session]);
  const lifetime = useMemo(() => ({ active: false }), [view]);
  useEffect(() => {
    lifetime.active = true;
    return () => {
      lifetime.active = false;
    };
  }, [lifetime]);
  const supported = session && ["scenario", "flow", "handler"].includes(session.base.kind);
  const version = session?.version;
  const changed = store.changed;
  useEffect(() => {
    if (!supported || !view?.source || view.version === version) return;
    const timer = setTimeout(() => {
      view.analyze();
      changed();
    }, 250);
    return () => clearTimeout(timer);
  }, [supported, view, version, changed]);

  if (!supported || !view || !session) return;
  const v = view,
    doc = session;
  if (!v.source) v.analyze();
  const model = v.version === version ? v.model : undefined;
  const rows = model?.rows ?? [];
  const index = v.selected.length === 1 ? v.selected[0] : undefined;
  const current = index == null ? undefined : rows[index];

  function dispatch(tr: Transaction) {
    if (doc.dispatch) doc.dispatch(tr);
    else doc.apply(tr);
  }
  function fail(message: string) {
    v.error = message;
    changed();
  }
  function run(action: () => void) {
    try {
      v.error = "";
      action();
    } catch (e) {
      fail(e instanceof Error ? e.message : "Use Source for this edit.");
    }
  }
  function mode(source: boolean) {
    v.error = "";
    v.analyze();
    if (!source && !v.model) {
      changed();
      return;
    }
    if (!source) v.followCursor();
    v.source = source;
    changed();
  }
  function select(i: number, range = false, toggle = false) {
    if (!rows[i]) return;
    v.error = "";
    if (range) {
      const start = Math.min(v.anchor, i);
      v.selected = Array.from({ length: Math.abs(v.anchor - i) + 1 }, (_, n) => start + n);
    } else {
      v.anchor = i;
      v.selected = !toggle
        ? [i]
        : v.selected.includes(i)
          ? v.selected.filter((n) => n !== i)
          : [...v.selected, i].sort((a, b) => a - b);
    }
    dispatch(doc.state.update({ selection: { anchor: rows[i].node.range![0] } }));
    changed();
  }
  function history(back: boolean) {
    (back ? undo : redo)({ state: doc.state, dispatch });
    v.error = "";
    v.analyze();
    changed();
  }
  function plan(edit: Edit) {
    if (!model || doc.version !== version) throw Error("The document changed. Try again.");
    return parseOutline(
      model.source.slice(0, edit.from) + edit.insert + model.source.slice(edit.to),
      model.json,
    );
  }
  function commit(edit: Edit | Edit[], next: Outline, selection: number[], insertion?: number) {
    const anchor = next.rows[selection[0] ?? -1]?.node.range?.[0];
    if (version == null || !doc.edit(version, Array.isArray(edit) ? edit : [edit], anchor))
      throw Error("The document changed. Try again.");
    v.model = next;
    v.version = doc.version;
    v.selected = selection;
    v.anchor = selection[0] ?? 0;
    v.insertion = insertion;
    v.error = "";
    changed();
  }
  function patch(values: Mapping, i?: number) {
    run(() => {
      if (!model || v.source || doc.version !== version) throw Error("The document changed. Try again.");
      const edits = structure(model, values, i);
      if (!edits.length) return;
      const next = parseOutline(doc.state.changes(edits).apply(doc.state.doc).toString(), model.json);
      verify(model, next, values, i);
      commit(edits, next, i == null ? [] : [i], i == null ? undefined : v.insertion);
    });
  }
  function update(i: number, path: string[], value: string) {
    if (!model || !rows[i]) return;
    const key = path.at(-1);
    if (key === "secret" && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(value)) throw Error("Enter a secret name.");
    if (key === "timeout" && value && !/^(0|[1-9]\d*)(\.\d+)?(ms|s|m)$/.test(value))
      throw Error("Use a duration such as 5s.");
    if (!value.trim() && !["intent", "timeout"].includes(key!) && path.join(".") !== "type.text")
      throw Error("Enter a value.");
    const edit = fieldEdit(model, rows[i], path, value);
    const next = plan(edit);
    if (next.rows.length !== rows.length) throw Error("Check this edit in Source.");
    commit(edit, next, [i], v.insertion);
  }
  function rearrange(blocks: Block[], selected: number[], insertion?: number) {
    if (!model) return;
    const edit = listEdit(model, blocks);
    const next = plan(edit);
    if (next.rows.length !== blocks.length) throw Error("Check this edit in Source.");
    commit(edit, next, selected, insertion);
  }
  function insert(items: Block[], at = v.insertion ?? rows.length) {
    const blocks = [...rows] as Block[];
    blocks.splice(at, 0, ...items);
    rearrange(
      blocks,
      items.map((_, n) => at + n),
      at + items.length < blocks.length ? at + items.length : undefined,
    );
  }
  function move(at: number) {
    if (!v.selected.length) return;
    const keep = rows.filter((_, i) => !v.selected.includes(i));
    const to = at - v.selected.filter((i) => i < at).length;
    keep.splice(to, 0, ...v.selected.map((i) => rows[i]!));
    if (keep.every((row, i) => row === rows[i])) return;
    rearrange(
      keep,
      v.selected.map((_, n) => to + n),
    );
  }
  function remove() {
    const remaining = rows.filter((_, i) => !v.selected.includes(i));
    rearrange(remaining, remaining.length ? [Math.min(v.selected[0]!, remaining.length - 1)] : []);
  }
  async function pasteSteps(input: string) {
    if (!model) return;
    const at = v.insertion ?? rows.length;
    try {
      const items = paste(model, input);
      const blocks: Block[] = [...rows];
      blocks.splice(at, 0, ...items);
      const next = plan(listEdit(model, blocks));
      const check = unwrap(
        await client.POST("/documents/validate", {
          body: { path: doc.base.path, source: next.source },
        }),
      );
      if (!lifetime.active) return;
      const error = check.diagnostics.find((d) => d.severity === "error");
      if (error) throw Error(error.message);
      if (doc.version !== version || v.source || at !== (v.insertion ?? rows.length))
        throw Error("The insertion point changed.");
      insert(items, at);
    } catch (e) {
      if (lifetime.active) fail(e instanceof Error ? e.message : "Could not paste steps.");
    }
  }
  function reveal(i: number) {
    const anchor = rows[i]?.node.range?.[0];
    if (anchor != null)
      dispatch(doc.state.update({ selection: { anchor }, effects: EditorView.scrollIntoView(anchor) }));
    mode(true);
  }
  return {
    v,
    doc,
    model,
    current,
    index,
    rows,
    select,
    history,
    mode,
    update,
    insert,
    move,
    remove,
    patch,
    pasteSteps,
    reveal,
    changed,
    run,
    fail,
  };
}
