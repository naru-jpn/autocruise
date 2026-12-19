import type { DocumentSession, Issue } from "../documents/session";
import { block, listEdit, parseOutline, type Block } from "../documents/outline.ts";

export function outline(doc: DocumentSession) {
  return parseOutline(doc.state.doc.toString(), doc.base.format === "json");
}

// A gap counts materialized steps before the action. Actions in the same
// gap retain admission order even when the user resolves them in reverse.
export function commit(doc: DocumentSession, at: number, items: Block[], issue?: Issue) {
  const model = outline(doc);
  if (at < 0 || at > model.rows.length) throw Error("Insertion point changed.");
  const blocks: Block[] = [...model.rows];
  blocks.splice(at, 0, ...items);
  const edit = listEdit(model, blocks);
  const next = parseOutline(doc.state.changes(edit).apply(doc.state.doc).toString(), model.json);
  if (next.rows.length !== blocks.length) throw Error("Could not insert the recorded step.");
  let after = false;
  const pending: Issue[] = [];
  for (const row of doc.pending) {
    if (row.key === issue?.key) {
      after = true;
      continue;
    }
    pending.push(row.at > at || (row.at === at && after) ? { ...row, at: row.at + items.length } : row);
  }
  if (issue && !after) throw Error("Action already reviewed.");
  // Use the new document's offsets so Properties follows the recorded action.
  const last = items.length ? next.rows[at + items.length - 1] : undefined;
  doc.record([edit], pending, last?.node.range?.[0]);
}
export function insert(doc: DocumentSession, at: number, step: Record<string, unknown>, issue?: Issue) {
  commit(doc, at, [block(outline(doc), step)], issue);
}
