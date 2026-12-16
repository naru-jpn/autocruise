import { snippetCompletion, type CompletionContext } from "@codemirror/autocomplete";
import { syntaxTree } from "@codemirror/language";
import type { Document } from "./session";

const roots = {
  scenario: "name app platform setup vars handlers steps",
  flow: "name inputs steps",
  handler: "name when steps fail limit timeout",
  suite: "name profile recovery handlers timeout ai_assert strict_locators retries scenarios",
  config: "",
};
const target = "id role text contains selector index";
const condition = "visible hidden app min_elements audio layout all any";
const fields: Record<string, string> = {
  tap: target + " at timeout", at: "x y", expect: condition + " timeout for review", when: condition,
  into: target, visible: target, hidden: target, setup: "relaunch open_url",
  type: "into text secret timeout", include: "flow with", vision: "prompt",
};
const verbs = {
  tap: '{ id: "${id}" }', type: '{ into: { id: "${id}" }, text: "${text}" }',
  expect: '{ visible: { id: "${id}" } }', scroll: "down", swipe: "{ from: { x: 0.8, y: 0.5 }, to: { x: 0.2, y: 0.5 }, duration: 300ms }", back: "{}",
  include: "${flow}", vision: '{ prompt: "${prompt}" }',
};

export function completionFor({ format, kind }: Pick<Document, "format" | "kind">) {
  return (ctx: CompletionContext) => {
    const { state, pos } = ctx;
    const line = state.doc.lineAt(pos);
    const prefix = line.text.slice(0, pos - line.from);
    const suffix = line.text.slice(pos - line.from);
    const word = ctx.matchBefore(/[a-z_]*/i);
    if (!word || (!ctx.explicit && !word.text)) return null;
    const before = prefix.slice(0, prefix.length - word.text.length);
    if (format === "toml") {
      if (before.trim()) return null;
      for (let i = line.number - 1; i > 0; i--) {
        const group = state.doc.line(i).text.match(/^\s*\[([^\]]+)\]/)?.[1];
        if (!group) continue;
        const names = group === "project" ? "name app scenarios_dir flows_dir handlers_dir suites_dir runs_dir" :
          group === "defaults" || group.startsWith("profiles.") ?
            "timeout handlers recovery retries ai_assert read_only" : "";
        if (!names) return null;
        return { from: word.from, options: names.split(" ").map(label => ({
          label, type: "property", apply: label + (/^\s*=/.test(suffix) ? "" : " = "),
        })) };
      }
      return null;
    }
    if (syntaxTree(state).resolveInner(pos, -1).name === "Comment") return null;
    const handler = kind === "handler";
    const keys = Object.keys(verbs).filter(k => !handler || !["include", "vision"].includes(k));
    let names: string;
    let step = false;
    const json = format === "json";
    if (json) {
      if (!/(?:^|[{,])\s*"?$/.test(before)) return null;
      let node = syntaxTree(state).resolveInner(pos, -1);
      while (node.name !== "Object" && node.parent) node = node.parent;
      if (node.name !== "Object") return null;
      if (node.parent?.name === "JsonText") names = roots[kind];
      else if (node.parent?.name === "Array") names = [...keys, "intent"].join(" ");
      else {
        const name = node.parent?.getChild("PropertyName");
        if (!name) return null;
        const field = state.sliceDoc(name.from + 1, name.to - 1);
        if (!Object.hasOwn(fields, field)) return null;
        names = fields[field]!;
      }
    } else if (/^\s*-\s+$/.test(before)) {
      if (kind === "suite") return null;
      let i = line.number;
      while (--i > 0 && !/^\w/.test(state.doc.line(i).text)) { /* find the enclosing block */ }
      if (!i || !/^steps\s*:/.test(state.doc.line(i).text)) return null;
      names = keys.join(" ");
      step = true;
    } else if (before === "") names = roots[kind];
    else {
      let parent = before.match(/(\w+):\s*\{(?:[^{}]*,)?\s*$/)?.[1];
      if (!parent && /^\s+$/.test(before)) {
        for (let i = line.number - 1; i > 0; i--) {
          const text = state.doc.line(i).text;
          if (!text.trim() || text.trimStart().startsWith("#")) continue;
          const match = text.match(/^(\s*(?:- )?)(\w+):\s*$/);
          if (match && match[1]!.length < before.length) { parent = match[2]; break; }
          if (text.search(/\S/) < before.length) break;
        }
      }
      if (!parent || !Object.hasOwn(fields, parent)) return null;
      names = fields[parent]!;
    }
    if (handler) names = names.replace(" secret", "");
    const options = [...new Set(names.split(" "))].map(label => {
      const existing = /^"?\s*:/.test(suffix);
      if (step && !existing && !suffix.trim()) {
        return snippetCompletion(label + ": " + verbs[label as keyof typeof verbs], { label, type: "function" });
      }
      const key = json ? (before.endsWith('"') ? "" : '"') + label + (suffix.startsWith('"') ? "" : '"') : label;
      return { label, type: "property", apply: key + (existing || suffix.startsWith('"') ? "" : ": ") };
    });
    return { from: word.from, options, validFor: /^[a-z_]*$/i };
  };
}
