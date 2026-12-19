import { EditorState, StateEffect, StateField, type Extension, type Transaction } from "@codemirror/state";
import { history, invertedEffects, isolateHistory } from "@codemirror/commands";
import type { Schema } from "../api/client";

export type Document = Schema["Document"];
export type Analysis = Schema["Analysis"];
export type Issue = NonNullable<Schema["RecordingWrite"]["draft"]>["pending"][number];
const issues = StateEffect.define<Issue[]>();
const outstanding = StateField.define<Issue[]>({
  create: () => [],
  update(value, tr) {
    for (const effect of tr.effects) if (effect.is(issues)) value = effect.value;
    return value;
  },
});
const undoIssues = invertedEffects.of((tr) =>
  tr.effects.some((e) => e.is(issues)) ? [issues.of(tr.startState.field(outstanding))] : [],
);

export type Edit = { from: number; to: number; insert: string };

// CodeMirror models one character per line break. Remember the exceptions in
// mixed files separately, including in history when a break is deleted.
function sourceState(source: string, extensions: Extension) {
  const endings = source.match(/\r\n?|\n/g) ?? [];
  const preferred = endings[0] ?? "\n";
  const mixed = endings.some((e) => e !== preferred);
  const restore = StateEffect.define<string[]>();
  const breaks = StateField.define<string[]>({
    create: () => endings,
    update(old, tr) {
      // Grouped undo carries inverse effects newest first.
      for (let i = tr.effects.length - 1; i >= 0; i--) {
        const effect = tr.effects[i]!;
        if (effect.is(restore)) return effect.value;
      }
      if (!tr.docChanged) return old;
      let multiline = false;
      tr.changes.iterChanges((from, to, _a, _b, text) => {
        if (text.lines > 1 || tr.startState.doc.lineAt(from).number !== tr.startState.doc.lineAt(to).number) {
          multiline = true;
        }
      });
      if (!multiline) return old;
      const next: string[] = [];
      let start = 0;
      tr.changes.iterChanges((from, to, _a, _b, text) => {
        const end = tr.startState.doc.lineAt(from).number - 1;
        for (; start < end; start++) next.push(old[start]!);
        for (let i = 1; i < text.lines; i++) next.push(preferred);
        start = tr.startState.doc.lineAt(to).number - 1;
      });
      return next.concat(old.slice(start));
    },
  });
  const state = EditorState.create({
    doc: source,
    extensions: [
      history(),
      outstanding,
      undoIssues,
      extensions,
      mixed
        ? [
            breaks,
            invertedEffects.of((tr) => (tr.docChanged ? [restore.of(tr.startState.field(breaks))] : [])),
          ]
        : [],
    ],
  });
  return {
    state,
    serialize(current: EditorState) {
      if (!mixed) return current.doc.sliceString(0, undefined, preferred);
      const separators = current.field(breaks);
      let i = 0;
      return current.doc.toString().replaceAll("\n", () => separators[i++]!);
    },
  };
}

export class DocumentSession {
  base: Document;
  state: EditorState;
  version = 0;
  scroll = { top: 0, left: 0 };
  analysis?: Analysis;
  saving = false;
  checking = false;
  request = 0;
  validation?: AbortController;
  rejected?: number;
  outdated = false;
  error?: string;
  conflict?: Document;
  private serialize: (state: EditorState) => string;
  private cached?: string;
  // When mounted, send planned changes through the same view as keyboard edits.
  dispatch?: (transaction: Transaction) => void;

  constructor(doc: Document, extensions: Extension = []) {
    this.base = doc;
    this.analysis = doc.revision === "" ? undefined : doc;
    const initial = sourceState(doc.source, extensions);
    this.state = initial.state;
    this.serialize = initial.serialize;
  }

  get source() {
    return (this.cached ??= this.serialize(this.state));
  }
  recording = false;
  get pending() {
    return this.state.field(outstanding);
  }
  record(changes: Edit[], pending: Issue[], anchor?: number) {
    const tr = this.state.update({
      changes,
      selection: anchor == null ? undefined : { anchor },
      effects: issues.of(pending),
      annotations: isolateHistory.of("full"),
    });
    if (this.dispatch) this.dispatch(tr);
    else this.apply(tr);
    if (anchor != null) {
      // CodeMirror uses the first post-edit selection for redo. Without
      // this checkpoint it maps the previous cursor through the insertion.
      const checkpoint = this.state.update({ selection: this.state.selection });
      if (this.dispatch) this.dispatch(checkpoint);
      else this.apply(checkpoint);
    }
  }
  get dirty() {
    return this.pending.length > 0 || this.base.revision === "" || this.source !== this.base.source;
  }
  get draft() {
    const { path, revision } = this.base;
    return this.dirty ? { path, revision, source: this.source } : undefined;
  }

  apply(tr: Transaction) {
    if (tr.startState !== this.state) throw new Error("Stale document transaction");
    this.state = tr.state;
    if (!tr.docChanged && !tr.effects.some((e) => e.is(issues))) return;
    this.validation?.abort();
    this.rejected = undefined;
    this.version++;
    this.request++;
    this.checking = false;
    this.cached = undefined;
    this.error = undefined;
    this.analysis = this.dirty || this.outdated ? undefined : this.base;
  }

  // A structured operation uses offsets in the same snapshot, in UTF-16.
  edit(expectedVersion: number, changes: Edit[], anchor?: number) {
    if (this.recording || this.pending.length || this.version !== expectedVersion) return false;
    const tr = this.state.update({
      changes,
      selection: anchor == null ? undefined : { anchor },
      annotations: isolateHistory.of("full"),
    });
    if (this.dispatch) this.dispatch(tr);
    else this.apply(tr);
    return true;
  }

  saved(doc: Document) {
    this.base = doc;
    this.rejected = undefined;
    this.outdated = false;
    this.conflict = undefined;
    this.error = undefined;
    if (!this.dirty) this.analysis = doc;
  }
}

// Core diagnostics are one-based Unicode code points. CM uses UTF-16 offsets.
export function location(state: EditorState, line = 1, column = 1) {
  const row = state.doc.line(Math.min(state.doc.lines, Math.max(1, line)));
  const from =
    row.from +
    Array.from(row.text)
      .slice(0, Math.max(0, column - 1))
      .join("").length;
  const char = state.doc.sliceString(from, from + 2).codePointAt(0);
  return { from, to: Math.min(row.to, from + (char && char > 65535 ? 2 : 1)) };
}

export class DocumentStore {
  reports = new Map<string, Analysis>();
  scan?: AbortController;
  progress = "";
  invalidate(path: string, config = false) {
    this.scan?.abort();
    this.progress = "";
    for (const [key, result] of this.reports) {
      if (config || key === path || result.dependencies?.includes(path)) this.reports.delete(key);
    }
    for (const target of this.sessions.values()) {
      if (
        target.base.path === path ||
        (!config && !["flow", "handler"].includes(this.sessions.get(path)?.base.kind ?? "")) ||
        !["scenario", "flow", "suite"].includes(target.base.kind)
      )
        continue;
      const deps = target.analysis?.dependencies;
      if (!config && deps?.length && !deps.includes(path)) continue;
      target.validation?.abort();
      target.request++;
      target.outdated = true;
      target.rejected = undefined;
      target.analysis = undefined;
      target.checking = false;
    }
  }
  sessions = new Map<string, DocumentSession>();
  private listeners = new Set<() => void>();
  private generation = 0;
  snapshot = () => this.generation;
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  };
  changed = () => {
    this.generation++;
    this.listeners.forEach((fn) => fn());
  };

  receive(doc: Document, extensions: Extension = [], reload = false) {
    const session = this.sessions.get(doc.path);
    if (
      !session ||
      reload ||
      (!session.recording && !session.dirty && !session.saving && doc.revision !== session.base.revision)
    ) {
      this.sessions.set(doc.path, new DocumentSession(doc, extensions));
    } else {
      session.conflict = doc.revision === session.base.revision ? undefined : doc;
      if (!session.dirty && !session.conflict && !session.outdated) session.analysis = doc;
    }
    this.changed();
  }

  get dirtyPaths() {
    return new Set(
      Array.from(this.sessions.values())
        .filter((s) => s.dirty)
        .map((s) => s.base.path),
    );
  }
}
