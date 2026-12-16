import { useContext, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { client, unwrap } from "../api/client";
import { map, str } from "../documents/structure";
import { parseOutline, title, type Step } from "../documents/outline";
import { Library, references } from "./Library";
import { Field } from "./Field";
import { variables } from "./DocumentProperties";
import { Button } from "../components/ui/Controls";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

function useFlow(name: string) {
  const lib = useContext(Library);
  const matches = references(lib, "flow").filter((r) => r.name === name);
  const path = matches.length === 1 ? matches[0]!.path : "";
  const draft = lib?.store.sessions.get(path);
  const query = useQuery({
    queryKey: ["document", path],
    enabled: !!path && !draft?.dirty,
    staleTime: 15000,
    queryFn: async ({ signal }) =>
      unwrap(await client.GET("/documents/{path}", { signal, params: { path: { path } } })),
  });
  const src = draft?.dirty ? draft.state.doc.toString() : query.data?.source.replace(/\r\n?/g, "\n");
  const outline = useMemo(() => {
    try {
      return (src && parseOutline(src, path.endsWith(".json"))) || undefined;
    } catch {
      return undefined;
    }
  }, [path, src]);
  return {
    lib,
    path,
    draft: draft?.dirty,
    outline,
    inputs: map(outline?.root.get("inputs", true)?.toJSON()),
    status: !name
      ? ""
      : !path
        ? matches.length
          ? "Ambiguous flow name"
          : "Flow not found"
        : query.isFetching && !outline
          ? "Loading flow…"
          : !outline
            ? "Check the flow in Source."
            : draft?.dirty
              ? "Draft preview · execution uses the saved flow."
              : "",
  };
}
export const flowName = (row: Step) =>
  str(row.node.get("include")) || str(map(row.node.get("include", true)?.toJSON()).flow);

export function Preview({ name, parents }: { name: string; parents: string[] }) {
  const { path, outline, status, lib } = useFlow(name);
  const [expanded, set] = useState<number>();
  if (parents.includes(path)) return <p>Circular flow reference · {name}</p>;
  return (
    <div className={css.preview}>
      <div className={css.line}>
        {status || "Read-only preview"}{" "}
        {path && (
          <Button variant="quiet" onClick={() => lib?.open(path)}>
            Open {name} ↗
          </Button>
        )}
      </div>
      {outline?.rows.map((row, i) => (
        <div key={i}>
          <button aria-expanded={expanded === i} onClick={() => set(expanded === i ? undefined : i)}>
            {i + 1}　{title(row.verb)}　{row.primary}
          </button>
          {expanded === i &&
            (row.verb === "include" ? (
              <Preview name={flowName(row)} parents={[...parents, path]} />
            ) : (
              <pre>{row.raw}</pre>
            ))}
        </div>
      ))}
    </div>
  );
}

export function FlowFields({ steps, row }: { steps: Steps; row?: Step }) {
  const [name, set] = useState(row ? flowName(row) : "");
  const { path, outline, inputs, status, lib } = useFlow(name);
  const args = map(map(row?.node.get("include", true)?.toJSON()).with);
  const save = (values: Record<string, unknown>) =>
    steps.patch({ include: Object.keys(values).length ? { flow: name, with: values } : name }, steps.index);
  const choices = references(lib, "flow").filter((r) => r.path !== steps.doc.base.path);
  const loaded = !!outline;
  const id = row ? "existing" : "new";
  return (
    <>
      {row ? (
        <label>
          Flow
          <select
            value={name}
            onChange={(e) =>
              steps.patch(
                { include: Object.keys(args).length ? { flow: e.target.value, with: args } : e.target.value },
                steps.index,
              )
            }
          >
            {!choices.some((r) => r.name === name) && <option>{name}</option>}
            {choices.map((r) => (
              <option key={r.path}>{r.name}</option>
            ))}
          </select>
        </label>
      ) : (
        <label>
          Flow
          <input
            autoFocus
            aria-invalid={!loaded}
            name="value"
            required
            list="flows"
            placeholder="Search flows…"
            value={name}
            onChange={(e) => set(e.target.value)}
          />
          <datalist id="flows">
            {choices.map((r) => (
              <option key={r.path} value={r.name} />
            ))}
          </datalist>
        </label>
      )}
      {row && path && (
        <Button variant="quiet" onClick={() => lib?.open(path)}>
          Open definition ↗
        </Button>
      )}
      {status && <p>{status}</p>}
      {outline?.rows.some((step) => step.node.hasIn(["type", "secret"])) && (
        <p>Uses secret input. Evidence is suppressed for the entire run.</p>
      )}
      {!row && (
        <input type="hidden" name="ready" value={loaded && path !== steps.doc.base.path ? "yes" : "no"} />
      )}
      <datalist id={id + "Vars"}>
        {variables(steps).map((k) => (
          <option key={k} value={"${" + k + "}"} />
        ))}
      </datalist>
      {Object.entries(inputs).map(([key, input]) => {
        const spec = map(input);
        const label = key + (spec.required ? " *" : "");
        const hint = str(spec.default) || "Value or variable";
        return row ? (
          <div className={css.line} key={key}>
            <Field
              field={["steps", steps.index!, "include", "with", key]}
              label={label}
              hint={hint}
              list={id + "Vars"}
              value={str(args[key])}
              save={(v) => save({ ...args, [key]: v })}
            />
            {Object.hasOwn(args, key) && (
              <Button
                onClick={() => {
                  const next = { ...args };
                  delete next[key];
                  save(next);
                }}
              >
                Reset
              </Button>
            )}
            {!!spec.required && !Object.hasOwn(args, key) && <span>Required</span>}
          </div>
        ) : (
          <label key={name + key}>
            {label}
            <input name={"arg:" + key} list={id + "Vars"} required={!!spec.required} placeholder={hint} />
          </label>
        );
      })}
      {loaded &&
        Object.keys(args)
          .filter((k) => !Object.hasOwn(inputs, k))
          .map((k) => (
            <div key={k} className={css.line}>
              Unknown argument · {k}
              <Button
                onClick={() => {
                  const next = { ...args };
                  delete next[k];
                  save(next);
                }}
              >
                Remove
              </Button>
            </div>
          ))}
    </>
  );
}
