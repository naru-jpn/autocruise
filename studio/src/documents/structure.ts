import { isMap, isNode, isScalar, isSeq, stringify, type YAMLMap } from "yaml";
import type { Outline } from "./outline";
import type { Edit } from "./session";

export type Mapping = Record<string, unknown>;
export const map = (value: unknown): Mapping =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as Mapping) : {};
export const str = (value: unknown) => (typeof value === "string" ? value : "");
const unsafe = "Use Source to preserve the formatting and comments in this section.";
function equal(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (Array.isArray(a)) return Array.isArray(b) && a.length === b.length && a.every((v, i) => equal(v, b[i]));
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(b)) return false;
  return (
    Object.keys(a).length === Object.keys(b).length &&
    Object.entries(a).every(([k, v]) => Object.hasOwn(b, k) && equal(v, map(b)[k]))
  );
}

// Patch individual mapping entries. Never serialize an unrelated step, even for JSON.
export function structure(model: Outline, changes: Mapping, index?: number): Edit[] {
  const { source, json, root } = model;
  const edits: Edit[] = [];
  const format = (v: unknown) =>
    json
      ? JSON.stringify(v)
      : stringify(v, { collectionStyle: "flow", lineWidth: 0, blockQuote: false }).trimEnd();
  function replace(from: number, to: number, insert: string) {
    if (!json && /(?:^|\s)#/.test(source.slice(from, to))) throw Error(unsafe);
    edits.push({ from, to, insert });
  }
  function patch(node: YAMLMap, values: Mapping) {
    const entries = node.items;
    if (!node.range || !entries.length) throw Error(unsafe);
    const adding: string[] = [];
    for (const [key, value] of Object.entries(values)) {
      const i = entries.findIndex((p) => isScalar(p.key) && p.key.value === key);
      if (i < 0) {
        if (value !== undefined) adding.push((json ? JSON.stringify(key) : key) + ": " + format(value));
        continue;
      }
      const pair = entries[i]!;
      const old = pair.value;
      if (!isNode(old) || !old.range || !isScalar(pair.key) || !pair.key.range) throw Error(unsafe);
      const from = old.range[0],
        to = source.slice(0, old.range[1]).trimEnd().length;
      if (value === undefined) {
        let start = pair.key.range[0],
          end = to;
        if (node.flow) {
          if (i + 1 < entries.length) {
            const next = entries[i + 1]!.key;
            if (!isScalar(next) || !next.range) throw Error(unsafe);
            end = next.range[0];
          } else if (i) start = source.lastIndexOf(",", start);
        } else {
          start = source.lastIndexOf("\n", start - 1) + 1;
          if (source.slice(start, pair.key.range[0]).trim()) throw Error(unsafe);
          const nl = source.indexOf("\n", end);
          end = nl < 0 ? source.length : nl + 1;
        }
        replace(start, end, "");
      } else if (!equal(old.toJSON(), value)) {
        // Update existing keys independently so a sibling's comments and quoting survive.
        if (isMap(old) && value && typeof value === "object" && !Array.isArray(value)) {
          const before = map(old.toJSON());
          if (key === "tap") {
            // Position edits must leave the locator, timeout and their comments untouched.
            const changes: Mapping = { ...map(value) };
            for (const name of Object.keys(before)) {
              if (!Object.hasOwn(changes, name)) changes[name] = undefined;
            }
            patch(old, changes);
            continue;
          }
          const after = map(value);
          if (
            Object.keys(before).length &&
            Object.keys(before).every((k) => Object.hasOwn(after, k)) &&
            Object.keys(after).every((k) => Object.hasOwn(before, k))
          ) {
            patch(old, after);
            continue;
          }
        }
        // Keep block layout for a sequence or nested mapping where possible.
        const block = (isMap(old) || isSeq(old)) && !old.flow;
        const indent = from - source.lastIndexOf("\n", from - 1) - 1;
        const rendered =
          block && typeof value === "object"
            ? stringify(value, { lineWidth: 0, blockQuote: false })
                .trimEnd()
                .replaceAll("\n", "\n" + " ".repeat(indent))
            : format(value);
        replace(from, to, rendered);
      }
    }
    if (adding.length) {
      if (node.flow) {
        const first = entries[0]!.key;
        if (!isScalar(first) || !first.range) throw Error(unsafe);
        const pos = first.range[0];
        replace(pos, pos, adding.join(", ") + ", ");
      } else {
        const key = entries[0]!.key;
        if (!isScalar(key) || !key.range) throw Error(unsafe);
        const pos = key.range[0];
        const indent = " ".repeat(pos - source.lastIndexOf("\n", pos - 1) - 1);
        replace(pos, pos, adding.join("\n" + indent) + "\n" + indent);
      }
    }
  }
  const node = index == null ? root : model.rows[index]?.node;
  if (!node) throw Error(unsafe);
  patch(node, changes);
  return edits.sort((a, b) => a.from - b.from || a.to - b.to);
}

export function verify(original: Outline, next: Outline, changes: Mapping, index?: number) {
  const expected = original.root.toJSON() as Mapping;
  const target = index == null ? expected : (expected.steps as Mapping[])[index]!;
  for (const [k, v] of Object.entries(changes)) {
    if (v === undefined) delete target[k];
    else target[k] = v;
  }
  if (!equal(expected, next.root.toJSON())) throw Error(unsafe);
}
