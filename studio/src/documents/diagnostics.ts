import { isNode, isScalar, parseDocument } from "yaml";
import type { Schema } from "../api/client";
import type { DocumentSession, DocumentStore } from "./session";
export type Issue = Schema["Diagnostic"];
export type Site = Schema["Location"];
export const stepOf = (site: Site) =>
  site.field?.[0] === "steps" && typeof site.field[1] === "number" ? site.field[1] : undefined;
export function atFile(d: Issue, path: string) {
  return d.path === path ? d : d.related?.find((loc) => loc.path === path);
}
export const rank = (a: Issue, b: Issue) =>
  ["error", "warning", "info"].indexOf(a.severity) - ["error", "warning", "info"].indexOf(b.severity);

export function groupIssues(issues: Issue[]) {
  const groups = new Map<string, Issue[]>();
  const seen = new Set<string>();
  for (const d of [...issues].sort(rank)) {
    const key = JSON.stringify([d.path, d.field, d.code, d.message]);
    if (seen.has(key)) continue;
    seen.add(key);
    const list = groups.get(d.path) ?? [];
    list.push(d);
    groups.set(d.path, list);
  }
  return groups;
}
export function known(store: DocumentStore) {
  const all = new Map(store.reports);
  for (const [path, session] of store.sessions) {
    if (session.analysis) all.set(path, session.analysis);
    else all.delete(path);
  }
  return groupIssues([...all.values()].flatMap((a) => a.diagnostics));
}

const cache = new WeakMap<DocumentSession, { version: number; tree: ReturnType<typeof parseDocument> }>();
export function nodeAt(session: DocumentSession, site: Site) {
  if (!site.field?.length || session.base.format === "toml") return;
  let parsed = cache.get(session);
  if (!parsed || parsed.version !== session.version) {
    parsed = {
      version: session.version,
      tree: parseDocument(session.state.doc.toString(), { logLevel: "silent", prettyErrors: false }),
    };
    cache.set(session, parsed);
  }
  if (parsed.tree.errors.length) return;
  for (let n = site.field.length; n > 0; n--) {
    const node = parsed.tree.getIn(site.field.slice(0, n), true);
    if (isNode(node) && node.range) return node;
  }
}

export function variableEdit(doc: DocumentSession, d: Issue) {
  if (!doc.analysis?.diagnostics.includes(d) || d.path !== doc.base.path || !d.variable || !d.replacement)
    return;
  const node = nodeAt(doc, d);
  if (!isScalar(node) || !node.range || typeof node.value !== "string") return;
  const [from, to] = node.range;
  const raw = doc.state.doc.sliceString(from, to);
  const needle = "${" + d.variable + "}";
  if (!raw.includes(needle)) return;
  return { from, to, insert: raw.replaceAll(needle, "${" + d.replacement + "}") };
}
