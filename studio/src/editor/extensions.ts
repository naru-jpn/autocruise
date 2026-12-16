import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, historyKeymap, indentWithTab } from "@codemirror/commands";
import { json } from "@codemirror/lang-json";
import { yaml } from "@codemirror/lang-yaml";
import { bracketMatching, foldGutter, foldKeymap, HighlightStyle, indentOnInput,
  StreamLanguage, syntaxHighlighting } from "@codemirror/language";
import { toml } from "@codemirror/legacy-modes/mode/toml";
import { lintKeymap } from "@codemirror/lint";
import { searchKeymap, highlightSelectionMatches } from "@codemirror/search";
import { EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from "@codemirror/view";
import { tags as t } from "@lezer/highlight";
import type { Document } from "../documents/session";
import { completionFor } from "../documents/completion";

const highlight = HighlightStyle.define([
  { tag: [t.propertyName, t.keyword, t.heading, t.attributeName], color: "var(--accent)" },
  { tag: t.comment, color: "var(--secondary)", fontStyle: "italic" },
  { tag: [t.number, t.bool, t.null], color: "var(--warning)" },
  { tag: t.string, color: "var(--ink)" },
  { tag: t.invalid, color: "var(--danger)" },
]);
const config = StreamLanguage.define(toml);
export function extensions(doc: Document) {
  return [
    doc.format === "yaml" ? yaml() : doc.format === "json" ? json() : config,
    EditorView.contentAttributes.of({ "aria-label": "Document source", spellcheck: "false", autocapitalize: "off" }),
    lineNumbers(), foldGutter(), highlightActiveLineGutter(), highlightActiveLine(),
    indentOnInput(), bracketMatching(), closeBrackets(), highlightSelectionMatches(),
    syntaxHighlighting(highlight),
    autocompletion({ override: [completionFor(doc)], defaultKeymap: false }),
    keymap.of([...completionKeymap, ...closeBracketsKeymap, ...searchKeymap, ...foldKeymap,
      ...lintKeymap, ...historyKeymap, ...defaultKeymap, indentWithTab]),
  ];
}
