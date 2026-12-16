import { TapPosition } from "./TapPosition";
import { map } from "../documents/structure";
import type { Point } from "../app/hitTest";
import { Inline } from "../app/Problems";
import { Expect } from "./Conditions";
import { FlowFields, flowName } from "./Flows";
import { variables } from "./DocumentProperties";
import { useState } from "react";
import { Button } from "../components/ui/Controls";
import { title, type Field, type Step } from "../documents/outline";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

export const intentField = (row: Step): Field => ({
  label: "Intent",
  value: row.intent,
  path: ["intent"],
  numeric: false,
});

export function Value({
  steps,
  field,
  index,
  close,
}: {
  steps: Steps;
  field: Field;
  index: number;
  close?: () => void;
}) {
  const [value, set] = useState(field.value);
  const [error, warn] = useState("");
  const name = field.path.at(-1)!;
  function commit() {
    if (value !== field.value) {
      try {
        steps.update(index, field.path, value);
      } catch (e) {
        warn(e instanceof Error ? e.message : "Check this value.");
        return;
      }
    }
    close?.();
  }
  const props = {
    value,
    "aria-label": field.label,
    autoFocus: !!close,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
      set(e.target.value);
      warn("");
    },
    onBlur: commit,
    onKeyDown: (e: React.KeyboardEvent) => {
      e.stopPropagation();
      if (e.nativeEvent.isComposing) return;
      if (e.key === "Enter") {
        e.preventDefault();
        e.currentTarget instanceof HTMLElement && e.currentTarget.blur();
      }
      if (e.key === "Escape") {
        e.preventDefault();
        set(field.value);
        warn("");
        close?.();
      }
    },
  };
  return (
    <div className={css.input}>
      {name === "scroll" ? (
        <select {...props}>
          <option>down</option>
          <option>up</option>
        </select>
      ) : (
        <input
          {...props}
          list={field.path.join(".") === "type.text" ? "typeVars" : undefined}
          autoComplete="off"
          spellCheck={false}
          onFocus={(e) => {
            if (close) e.target.select();
          }}
          placeholder={name === "timeout" ? "Default" : name === "intent" ? "Add intent" : ""}
        />
      )}
      {error && <small role="alert">{error}</small>}
    </div>
  );
}

export function StepProperties({ steps }: { steps: Steps }) {
  const { v, current: row, index, doc } = steps;
  if (!row || index == null)
    return (
      <div className={css.info}>
        {v.selected.length > 1 && steps.model
          ? v.selected.length + " steps selected"
          : steps.model
            ? "Select a step to inspect its properties."
            : "Check the document in Source."}
      </div>
    );
  const tap = row.verb === "tap" ? map(row.node.get("tap", true)?.toJSON()) : undefined;
  const fields = ["expect", "include"].includes(row.verb)
    ? []
    : row.fields.filter((f) => !(tap && f.path[1] === "at") && (f.path.length > 1 || f.path[0] !== "intent"));
  if (["tap", "type"].includes(row.verb) && !row.node.hasIn([row.verb, "timeout"])) {
    fields.push({ label: "timeout", path: [row.verb, "timeout"], value: "", numeric: false });
  }
  return (
    <div className={css.props}>
      <header>
        <strong>{title(row.verb)}</strong> Step {index + 1}
        {!v.source && (
          <Button variant="quiet" onClick={() => steps.reveal(index)}>
            Show source
          </Button>
        )}
      </header>
      {row.verb === "expect" && <Expect steps={steps} />}
      {row.verb === "include" && <FlowFields key={index + flowName(row)} row={row} steps={steps} />}
      {row.verb === "type" && (
        <>
          <datalist id="typeVars">
            {variables(steps).map((k) => (
              <option key={k} value={"${" + k + "}"} />
            ))}
          </datalist>
          {row.node.hasIn(["type", "secret"]) && (
            <p>Secret name only. Evidence is suppressed for the entire run. Disable AI and recovery.</p>
          )}
        </>
      )}
      {tap && !("point" in tap) && (
        <TapPosition key={doc.base.path + "/" + index} index={index}
          value={tap.at as Point | undefined}
          change={at => {
            const next = { ...tap, at };
            if (!at) delete next.at;
            steps.patch({ tap: next }, index);
          }} />
      )}
      {[...fields, intentField(row)].map((f) => (
        <label
          data-field={JSON.stringify(["steps", index, ...f.path])}
          key={[doc.base.path, doc.version, index, ...f.path].join("/")}
        >
          <span>{f.label.replace(/\bid\b/g, "ID")}</span>
          <Value steps={steps} field={f} index={index} />
          <Inline field={["steps", index, ...f.path]} />
        </label>
      ))}
    </div>
  );
}
