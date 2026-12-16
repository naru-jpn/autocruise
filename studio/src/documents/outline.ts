import { isNode, isAlias, isMap, isScalar, isSeq, parseDocument, visit, type YAMLMap } from "yaml";
import type { Edit } from "./session";

export const verbs = ["tap", "type", "expect", "scroll", "swipe", "back", "include", "vision"] as const;
export type Verb = (typeof verbs)[number];
export const title = (v: string) => (v === "include" ? "Flow" : v.slice(0, 1).toUpperCase() + v.slice(1));
export type Field = { label: string; path: string[]; value: string; numeric: boolean };
export type Step = {
  verb: Verb;
  intent: string;
  primary: string;
  detail: string;
  timeout: string;
  from: number;
  to: number;
  raw: string;
  node: YAMLMap;
  fields: Field[];
};
export type Outline = {
  root: YAMLMap;
  source: string;
  name: string;
  rows: Step[];
  json: boolean;
  indent: string;
  inline: boolean;
  start: number;
  end: number;
  gap: string;
};
export type Block = Pick<Step, "raw">;
const unsafe = "This structure needs Source editing.";
const text = (v: unknown) => (typeof v === "string" ? v : "");
const simple = (v: unknown) => v !== null && ["string", "number", "boolean"].includes(typeof v);

function describe(node: YAMLMap) {
  const keys = verbs.filter((key) => node.has(key));
  const verb = keys[0];
  if (!verb || keys.length !== 1) throw Error("Each step needs one action. Check Source.");
  const intent = text(node.get("intent"));
  const data = node.get(verb);
  const args = isMap(data) ? data : undefined;
  const fields: Field[] = [];
  function collect(map: YAMLMap, path: string[]) {
    for (const { key, value } of map.items) {
      if (!isScalar(key) || typeof key.value !== "string") throw Error(unsafe);
      const name = key.value;
      const full = [...path, name];
      if (isMap(value)) collect(value, full);
      else if (
        isScalar(value) &&
        simple(value.value) &&
        name !== "intent" &&
        typeof value.value !== "boolean"
      ) {
        fields.push({
          label: full.slice(1).join(" · ") || title(name),
          path: full,
          value: String(value.value),
          numeric: typeof value.value === "number",
        });
      }
    }
  }
  collect(node, []);
  const timeout = text(args?.get("timeout"));
  const target = (map: unknown) =>
    isMap(map)
      ? map.items
          .filter(
            (p) =>
              isScalar(p.key) &&
              ["id", "role", "text", "selector", "index", "contains"].includes(String(p.key.value)),
          )
          .map((p) => String(p.key) + ": " + String(p.value))
          .join(" · ")
      : text(map);
  let detail = "",
    primary = "";
  switch (verb) {
    case "tap":
      detail = target(args);
      primary = detail || (args?.has("point") ? "Screen coordinates" : "Missing target");
      break;
    case "type":
      primary = args?.has("secret")
        ? "Secret · " + text(args.get("secret"))
        : JSON.stringify(text(args?.get("text")));
      detail = "into: " + (target(args?.get("into")).replace(/^id: /, "") || "Missing target");
      if (intent) detail = primary + " · " + detail;
      break;
    case "expect": {
      const key = ["visible", "hidden", "all", "any", "app", "min_elements", "layout", "audio"].find((k) =>
        args?.has(k),
      );
      const value = key && args?.get(key);
      primary = !key
        ? "Missing condition"
        : isSeq(value)
          ? title(key) + " · " + value.items.length + " conditions"
          : title(key) + (target(value) ? " · " + target(value) : simple(value) ? " · " + String(value) : "");
      if (args?.get("for")) primary += " · For " + args.get("for");
      detail = primary;
      break;
    }
    case "swipe":
      primary = text(args?.get("duration"));
      detail = ["from","to"].map(k => {
        const p = args?.get(k);
        return isMap(p) ? "(" + String(p.get("x")) + ", " + String(p.get("y")) + ")" : "?";
      }).join(" → ");
      break;
    case "scroll":
      primary = title(text(data));
      detail = primary;
      break;
    case "back":
      primary = "Go back";
      break;
    case "include":
      primary = text(data) || text(args?.get("flow"));
      detail = "flows/" + primary;
      break;
    case "vision":
      primary = text(args?.get("prompt"));
      detail = primary;
      break;
  }
  if (!intent && primary === detail) detail = "";
  return { verb, intent, primary: intent || primary, detail, fields, timeout };
}

function startOfLine(source: string, pos: number) {
  return source.lastIndexOf("\n", pos - 1) + 1;
}

export function parseOutline(source: string, json = false): Outline {
  if (json) JSON.parse(source);
  const doc = parseDocument(source, { prettyErrors: false, logLevel: "error" });
  if (doc.errors.length || doc.warnings.length || !isMap(doc.contents))
    throw Error("Check the syntax in Source.");
  visit(doc, {
    Node(_, n) {
      if (isAlias(n) || n.anchor || n.tag || (isScalar(n) && n.type?.startsWith("BLOCK")))
        throw Error(unsafe);
    },
  });
  const root = doc.contents;
  const seq = root.get("steps");
  if (!root.has("steps") && root.has("when") && root.has("fail")) {
    return {root, source, rows:[], json, inline:false, indent:"", start:0,end:0,gap:"",name:text(root.get("name"))};
  }
  if (!isSeq(seq) || !seq.range) throw Error("Open Source to define a steps list.");
  const inline = !!seq.flow;
  let indent = "";
  const rows: Step[] = [];
  for (const node of seq.items) {
    if (!isMap(node) || !node.range) throw Error(unsafe);
    let [from, to] = node.range;
    if (!inline) {
      const line = startOfLine(source, from);
      const prefix = source.slice(line, from).match(/^( *)- +$/);
      if (!prefix || (rows.length && prefix[1] !== indent)) throw Error(unsafe);
      indent = prefix[1]!;
      from = line;
      while (from > 0) {
        const prev = startOfLine(source, from - 1);
        if (!source.slice(prev, from).startsWith(indent + "#")) break;
        from = prev;
      }
      // Block map ranges sometimes include a following document comment.
      while (to > from && /\s/.test(source[to - 1]!)) to--;
      if (node.flow) {
        const nl = source.indexOf("\n", to);
        to = nl < 0 ? source.length : nl;
      }
      while (source.slice(startOfLine(source, to), to).trimStart().startsWith("#")) {
        to = startOfLine(source, to) - 1;
      }
      const nl = source.indexOf("\n", to);
      to = nl < 0 ? source.length : nl;
    }
    const prev = rows.at(-1);
    if (prev && (from < prev.to || !(inline ? /^\s*,\s*$/ : /^\s+$/).test(source.slice(prev.to, from)))) {
      throw Error("Use Source to preserve the comments between steps.");
    }
    rows.push({ ...describe(node), node, from, to, raw: source.slice(from, to) });
  }
  // Expand an empty block-style document's first insertion into YAML list lines.
  if (
    !json &&
    inline &&
    !rows.length &&
    !doc.contents.flow &&
    /^\[ *\]$/.test(source.slice(seq.range[0], seq.range[1])) &&
    /^ *(?:\n|$)/.test(source.slice(seq.range[1]))
  ) {
    const line = startOfLine(source, seq.range[0]);
    const prefix = source.slice(line, seq.range[0]);
    const sameLine = /^( *)steps: +$/.exec(prefix);
    if (sameLine || /^ *$/.test(prefix)) {
      return {
        root, source,
        rows,
        json,
        inline: false,
        indent: sameLine ? sameLine[1] + "  " : prefix,
        start: sameLine ? line + prefix.trimEnd().length : line,
        end: seq.range[1],
        gap: "\n",
        name: text(doc.contents.get("name")),
      };
    }
  }
  const start = rows[0]?.from ?? seq.range[0] + 1;
  const end = rows.at(-1)?.to ?? start;
  if (inline && /#/.test(source.slice(seq.range[0], seq.range[1])) && !json) throw Error(unsafe);
  const gap =
    rows.length > 1
      ? source.slice(rows[0]!.to, rows[1]!.from)
      : inline
        ? "," +
          (source.slice(seq.range[0], start).includes("\n") ? source.slice(seq.range[0] + 1, start) : " ")
        : "\n";
  return { root, source, rows, json, inline, indent, gap, start, end, name: text(doc.contents.get("name")) };
}

export function scalar(value: string, json = false, original = "") {
  if (!json && !/[\x00-\x1f\x7f-\x9f\u2028\u2029]/.test(value)) {
    if (original.startsWith("'")) return "'" + value.replaceAll("'", "''") + "'";
    if (
      !original.startsWith('"') &&
      /^[a-z_][a-z_0-9./ -]*$/i.test(value) &&
      !/^(true|false|null|yes|no|on|off)$/i.test(value) &&
      !value.endsWith(" ")
    )
      return value;
  }
  return JSON.stringify(value).replace(
    /[\x7f-\x9f\u2028\u2029]/g,
    (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
  );
}

export function fieldEdit(model: Outline, row: Step, path: string[], value: string): Edit {
  const { source, json } = model;
  const parent = path.length === 1 ? row.node : row.node.getIn(path.slice(0, -1), true);
  const key = path.at(-1)!;
  if (!isMap(parent)) throw Error(unsafe);
  const node = parent.get(key, true);
  const optional = (key === "timeout" && path.length === 2) || (key === "intent" && path.length === 1);
  if (value === "" && optional) {
    const idx = parent.items.findIndex((p) => isScalar(p.key) && p.key.value === key);
    const pair = parent.items[idx];
    if (!pair || !isScalar(pair.key) || !pair.key.range || !isScalar(node) || !node.range)
      throw Error(unsafe);
    let from = pair.key.range[0],
      to = node.range[1];
    if (parent.flow) {
      const other = parent.items[idx + 1]?.key ?? parent.items[idx - 1]?.value;
      if (!isNode(other) || !other.range) throw Error(unsafe);
      if (parent.items[idx + 1]) to = other.range[0];
      else from = other.range[1];
    } else {
      const line = startOfLine(source, from);
      const next = source.indexOf("\n", to);
      if (source.slice(to, next < 0 ? undefined : next).trim()) throw Error(unsafe);
      if (source.slice(line, from).includes("-")) {
        const following = parent.items[idx + 1]?.key;
        if (!isNode(following) || !following.range) throw Error(unsafe);
        to = following.range[0];
      } else {
        from = line - 1;
        to = next < 0 ? source.length : next;
      }
    }
    if (source.slice(from, to).includes("#")) throw Error(unsafe);
    return { from, to, insert: "" };
  }
  if (isScalar(node) && node.range) {
    const [from, to] = node.range;
    if (node.type === "QUOTE_DOUBLE" || node.type === "QUOTE_SINGLE") {
      if (source.slice(from, to).includes("\n")) throw Error(unsafe);
    }
    if (typeof node.value === "number" && !/^\d+(\.\d+)?$/.test(value)) throw Error("Enter a number.");
    return {
      from,
      to,
      insert: typeof node.value === "number" ? value : scalar(value, json, source.slice(from, to)),
    };
  }
  if (node || !optional || !parent.range) throw Error(unsafe);
  const item =
    (json ? JSON.stringify(key) : key) + ": " + (key === "timeout" && !json ? value : scalar(value, json));
  if (parent.flow) {
    const last = parent.items.at(-1)?.value;
    if (last && (!isNode(last) || !last.range)) throw Error(unsafe);
    const from = isNode(last) ? last.range![1] : parent.range[0] + 1;
    return { from, to: from, insert: (last ? ", " : "") + item };
  }
  const from = parent.range[0];
  return { from, to: from, insert: item + "\n" + " ".repeat(from - startOfLine(source, from)) };
}

// Keep the byte content of each surviving block and preserve existing gaps.
export function listEdit(model: Outline, blocks: Block[]): Edit {
  const { source, rows, start, end, inline, gap } = model;
  if (!blocks.length && !inline) return { from: start, to: end, insert: model.indent + "[]" };
  let insert = !inline && !rows.length && source[start - 1] === ":" ? "\n" : "";
  blocks.forEach((block, i) => {
    if (i) insert += i < rows.length ? source.slice(rows[i - 1]!.to, rows[i]!.from) : gap;
    insert += block.raw;
  });
  let from = start,
    to = end;
  const old = source.slice(start, end);
  if (insert === old) return { from, to: from, insert: "" };
  let left = 0,
    right = 0;
  while (left < Math.min(old.length, insert.length) && old[left] === insert[left]) left++;
  while (right < Math.min(old.length, insert.length) - left && old.at(-1 - right) === insert.at(-1 - right))
    right++;
  from += left;
  to -= right;
  return { from, to, insert: insert.slice(left, insert.length - right) };
}

export function block(model: Outline, data: Record<string, unknown>): Block {
  if (model.inline) return { raw: JSON.stringify(data) };
  const [verb, args] = Object.entries(data)[0]!;
  function render(value: unknown): string {
    if (value && typeof value === "object") {
      const pairs = Object.entries(value).map(([k, v]) => k + ": " + render(v));
      return pairs.length ? "{ " + pairs.join(", ") + " }" : "{}";
    }
    return typeof value === "string" ? scalar(value) : JSON.stringify(value);
  }
  const body = render(args);
  return { raw: model.indent + "- " + verb + ": " + body };
}

export function clipboard(model: Outline, selected: number[]) {
  const raw = selected.map((i) => model.rows[i]!.raw);
  return model.inline
    ? "[" + raw.join(", ") + "]"
    : raw
        .map((s) =>
          s
            .split("\n")
            .map((line) => line.slice(model.indent.length))
            .join("\n"),
        )
        .join("\n");
}

export function paste(model: Outline, input: string) {
  const lines = input.trimEnd().split(/\r?\n/);
  const inline = input.trimStart().startsWith("[");
  const src = inline ? "steps: " + input.trim() : "steps:\n" + lines.map((s) => "  " + s).join("\n");
  const other = parseOutline(src);
  if (!other.rows.length) throw Error("Paste a list of steps.");
  if (model.inline === other.inline && !model.json && model.inline) return other.rows;
  return other.rows.map((r) => {
    if (model.inline) {
      if (r.raw.includes("#") && !model.json) throw Error(unsafe);
      return { raw: JSON.stringify(r.node.toJSON()) };
    }
    if (other.inline) return { raw: model.indent + "- " + r.raw };
    return {
      raw: r.raw
        .split("\n")
        .map((line) => model.indent + line.slice(other.indent.length))
        .join("\n"),
    };
  });
}
