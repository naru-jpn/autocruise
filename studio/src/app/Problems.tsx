import { createContext, useContext, useState } from "react";
import { Button } from "../components/ui/Controls";
import { groupIssues, stepOf, variableEdit, type Issue, type Site } from "../documents/diagnostics";
import type { useDocuments } from "../api/documents";
import type { Steps } from "../editor/useSteps";
import { map } from "../documents/structure";
import css from "./App.module.css";

export const Review = createContext<{
  go: (issue: Issue, source?: boolean) => void;
  properties: () => void;
  show: () => void;
  inspect: () => void;
}>({ properties: () => {}, go: () => {}, show: () => {}, inspect: () => {} });
export const Fields = createContext<Issue[]>([]);
export function Inline({ field }: { field: (string | number)[] }) {
  const issue = useContext(Fields).find((d) => JSON.stringify(d.field) === JSON.stringify(field));
  if (!issue) return null;
  return (
    <small className={css.inline} data-severity={issue.severity}>
      {issue.message}
    </small>
  );
}
export function Marker({ prefix }: { prefix: (string | number)[] }) {
  const issue = useContext(Fields).find((d) => prefix.every((k, i) => d.field?.[i] === k));
  return issue ? (
    <span data-severity={issue.severity} title={issue.message}>
      {" "}
      · {issue.severity}
    </span>
  ) : null;
}
const label = (d: Site) => (stepOf(d) != null ? "Step " + (stepOf(d)! + 1) : d.line ? "Line " + d.line : "");
export function Problems({
  workspace,
  steps,
  paths,
  groups,
}: {
  workspace: ReturnType<typeof useDocuments>;
  steps?: Steps;
  paths: string[];
  groups: Map<string, Issue[]>;
}) {
  const [filter, set] = useState("all");
  const [project, scope] = useState(false);
  const { go, inspect } = useContext(Review);
  const { store, session } = workspace;
  const list = project ? groups : groupIssues(session?.analysis?.diagnostics ?? []);
  const count = [...list.values()].flat().filter((d) => filter === "all" || d.severity === filter).length;
  return (
    <div className={css.problems}>
      <div className={css.filters}>
        <select
          aria-label="Scope"
          value={project ? "project" : "current"}
          onChange={(e) => scope(e.target.value === "project")}
        >
          <option value="current">Current</option>
          <option value="project">Project</option>
        </select>
        <select aria-label="Severity" value={filter} onChange={(e) => set(e.target.value)}>
          <option value="all">All</option>
          <option value="error">Errors</option>
          <option value="warning">Warnings</option>
          <option value="info">Info</option>
        </select>
        <Button
          variant="quiet"
          disabled={!!store.scan && !store.scan.signal.aborted}
          onClick={() => {
            scope(true);
            void workspace.scanProject(paths);
          }}
        >
          Validate project
        </Button>
        {project && <span role="status">{store.progress || "Known files only"}</span>}
      </div>
      {!count && (
        <p>{!project && !session?.analysis ? "Waiting for validation…" : "No matching problems."}</p>
      )}
      {[...list].map(([path, items]) => {
        const issues = items.filter((d) => filter === "all" || d.severity === filter);
        if (!issues.length) return null;
        return (
          <details open key={path}>
            <summary>
              {path} · {issues.length}
            </summary>
            {issues.map((d, i) => {
              const local = session?.base.path === path && session.analysis?.diagnostics.includes(d);
              const edit = local ? variableEdit(session, d) : undefined;
              const define =
                local &&
                d.variable &&
                steps?.model &&
                !steps.v.source &&
                ["scenario", "flow"].includes(session.base.kind);
              return (
                <div key={i} className={css.issue}>
                  <button className={css.problem} onClick={() => go(d)}>
                    <span data-severity={d.severity}>{d.severity}</span> {d.message} <small>{label(d)}</small>
                  </button>
                  {d.related?.map((site, j) => (
                    <button key={j} className={css.trail} onClick={() => go({ ...d, ...site, related: [] })}>
                      From {site.path} · {label(site)}
                    </button>
                  ))}
                  {session && edit && (
                    <Button
                      onClick={() => {
                        const fresh = variableEdit(session, d);
                        if (fresh && session.edit(session.version, [fresh], fresh.from)) store.changed();
                      }}
                    >
                      Change to {d.replacement}
                    </Button>
                  )}
                  {define && (
                    <Button
                      onClick={() => {
                        if (!steps || !d.variable || !session.analysis?.diagnostics.includes(d)) return;
                        const flow = session.base.kind === "flow";
                        const key = flow ? "inputs" : "vars";
                        const entries = map(steps.model?.root.get(key, true)?.toJSON());
                        if (Object.hasOwn(entries, d.variable)) return;
                        steps.patch({ [key]: { ...entries, [d.variable]: flow ? { required: true } : "" } });
                        if (!steps.v.error) go({ ...d, field: [key, d.variable] });
                      }}
                    >
                      Define {d.variable}
                    </Button>
                  )}
                  {d.argument && <Button onClick={() => go(d)}>Enter {d.argument}</Button>}
                  {d.code === "locator.positional" && <Button onClick={inspect}>Inspect element</Button>}
                </div>
              );
            })}
          </details>
        );
      })}
    </div>
  );
}
