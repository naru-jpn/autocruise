import { TapPosition } from "./TapPosition";
import type { Point } from "../app/hitTest";
import { FlowFields } from "./Flows";
import { variables } from "./DocumentProperties";
import { useEffect, useRef, useState } from "react";
import { ChevronRight, Search } from "lucide-react";
import type { Schema } from "../api/client";
import { pickedTarget, reason, type PickAction } from "../app/locatorView";
import { Button } from "../components/ui/Controls";
import { block, title, verbs, type Verb } from "../documents/outline";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

const hints = {
  tap: "Tap an element",
  type: "Enter text",
  expect: "Check visible or hidden",
  swipe: "Swipe between two screen positions",
  scroll: "Scroll the screen",
  back: "Navigate back",
  include: "Include a flow",
  vision: "Evaluate a prompt",
};

type Props = {
  steps: Steps;
  at: number;
  close: () => void;
  picked?: { candidate: Schema["Candidate"]; verb: PickAction; at?: Point };
};

export function AddStep({ steps, at, close, picked }: Props) {
  const [tapAt, setTapAt] = useState<Point>();
  const [position, setPosition] = useState(at);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, search] = useState("");
  const [verb, choose] = useState<Verb | undefined>(picked?.verb);
  const [cursor, select] = useState(0);
  const [kind, setKind] = useState("text");
  const handler = steps.doc.base.kind === "handler";
  const options = verbs.filter(
    (k) =>
      !(handler && ["vision", "include"].includes(k)) &&
      (title(k) + " " + hints[k]).toLowerCase().includes(query.trim().toLowerCase()),
  );
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  function add(data: Record<string, unknown>) {
    try {
      steps.insert([block(steps.model!, data)], position);
      close();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not add step.");
    }
  }
  function start(v: Verb) {
    if (v === "back") add({ back: {} });
    else choose(v);
  }
  return (
    <dialog
      ref={dialog}
      className={css.dialog}
      aria-label="Add step"
      onCancel={close}
      onKeyDown={(e) => e.stopPropagation()}
    >
      <header>
        <strong>{verb ? "Add " + title(verb) : "Add step"}</strong>
        {!picked && (at === 0 ? "At start" : at === steps.rows.length ? "At end" : "After step " + at)}
      </header>
      {!verb ? (
        <>
          <label className={css.search}>
            <Search />
            <input
              autoFocus
              aria-label="Search steps"
              placeholder="Search steps…"
              value={query}
              onChange={(e) => {
                search(e.target.value);
                select(0);
              }}
              onKeyDown={(e) => {
                if (e.nativeEvent.isComposing || !options.length) return;
                if (e.key === "Enter") {
                  e.preventDefault();
                  start(options[cursor]!);
                }
                if (["ArrowUp", "ArrowDown"].includes(e.key)) {
                  e.preventDefault();
                  select((cursor + (e.key === "ArrowDown" ? 1 : -1) + options.length) % options.length);
                }
              }}
            />
          </label>
          {options.map((v, i) => (
            <button
              type="button"
              key={v}
              className={css.option}
              data-active={i === cursor}
              onMouseEnter={() => select(i)}
              onClick={() => start(v)}
            >
              <strong>{title(v)}</strong>
              <span>{hints[v]}</span>
              <ChevronRight />
            </button>
          ))}
          {!options.length && <p>No matching steps.</p>}
          <footer>
            <Button onClick={close}>Cancel</Button>
          </footer>
        </>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const data = new FormData(e.currentTarget);
            const read = (key: string) => String(data.get(key) ?? "");
            const target = picked ? pickedTarget(picked.candidate) : { [read("by")]: read("target") };
            const value = read("value");
            if (verb === "include") {
              if (read("ready") !== "yes")
                return setError("Choose an available flow before adding this step.");
              const args = Object.fromEntries(
                [...data.entries()]
                  .filter(([k, v]) => k.startsWith("arg:") && v !== "")
                  .map(([k, v]) => [k.slice(4), v]),
              );
              add({ include: Object.keys(args).length ? { flow: value, with: args } : value });
              return;
            }
            if (verb === "swipe") {
              const point = (k:string) => ({ x:Number(read(k+"x")), y:Number(read(k+"y")) });
              add({swipe:{from:point("from"),to:point("to"),duration:read("duration")+"ms"}});
              return;
            }
            const action =
              verb === "tap"
                ? tapAt ? { ...target, at: tapAt } : target
                : verb === "expect"
                  ? { [read("check")]: target }
                  : verb === "type"
                    ? {
                        into: target,
                        [kind === "secret" ? "secret" : "text"]:
                          kind === "variable" ? "${" + value + "}" : value,
                      }
                    : verb === "vision"
                      ? { prompt: value }
                      : value;
            add({ [verb]: action });
          }}
        >
          {picked && (
            <div className={css.picked}>
              <strong>{steps.doc.base.path}</strong>
              <label>
                Insert
                <select value={position} onChange={(e) => setPosition(Number(e.target.value))}>
                  <option value={0}>At start</option>
                  {steps.rows.map((row, i) => (
                    <option key={i} value={i + 1}>
                      {i === steps.rows.length - 1 ? "At end · " : ""}After {i + 1} · {title(row.verb)}{" "}
                      {row.primary}
                    </option>
                  ))}
                </select>
              </label>
              <code>{picked.candidate.yaml}</code>
              <span>
                {picked.candidate.total > 1 && picked.candidate.target.index == null
                  ? `Matches ${picked.candidate.total} elements on this screen.`
                  : reason(picked.candidate)}
              </span>
            </div>
          )}
          {verb === "tap" && <TapPosition picked={picked?.at} value={tapAt} change={setTapAt} />}
          {verb === "expect" && (
            <label>
              Condition
              <select name="check" defaultValue={query.includes("hidden") ? "hidden" : "visible"}>
                <option>visible</option>
                <option>hidden</option>
              </select>
            </label>
          )}
          {!picked && ["type", "tap", "expect"].includes(verb) && (
            <label>
              Target
              <span className={css.target}>
                <select name="by" aria-label="Locator field">
                  {["id", "text", "role", "contains", "selector"].map((k) => (
                    <option key={k}>{k}</option>
                  ))}
                </select>
                <input
                  name="target"
                  aria-label="Target value"
                  autoFocus
                  required
                  pattern=".*\S.*"
                  placeholder="Element value"
                />
              </span>
            </label>
          )}
          {verb === "type" && (
            <label>
              Value
              <datalist id="variableNames">
                {variables(steps).map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </datalist>
              <span className={css.target}>
                <select value={kind} aria-label="Value kind" onChange={(e) => setKind(e.target.value)}>
                  <option value="text">Text</option>
                  {!handler && <option value="variable">Variable</option>}
                  {!handler && <option value="secret">Secret</option>}
                </select>
                <input
                  autoFocus={!!picked}
                  list={kind === "variable" ? "variableNames" : undefined}
                  key={kind}
                  name="value"
                  required
                  aria-label="Input value"
                  autoComplete="off"
                  pattern={
                    kind === "secret"
                      ? "[A-Za-z_][A-Za-z0-9_]*"
                      : kind === "variable"
                        ? "[A-Za-z0-9_]+"
                        : undefined
                  }
                  placeholder={
                    kind === "secret"
                      ? "Secret name only"
                      : kind === "variable"
                        ? "Variable name"
                        : "Enter text"
                  }
                />
              </span>
            </label>
          )}
          {verb === "swipe" && <>
            {["from","to"].flatMap(k=>["x","y"].map(axis=>
              <label key={k+axis}>{title(k)} {axis}
                <input required type="number" min="0" max="0.999999" step="any" name={k+axis}
                  defaultValue={axis==="y"?0.5:k==="from"?0.8:0.2}/>
              </label>))}
            <label>Duration (ms)<input name="duration" required type="number" min="80" max="1200" defaultValue="300"/></label>
          </>}
          {verb === "scroll" && (
            <label>
              Direction
              <select name="value">
                <option>down</option>
                <option>up</option>
              </select>
            </label>
          )}
          {verb === "include" && <FlowFields steps={steps} />}
          {kind === "secret" && (
            <p>
              Enter the environment variable name only. Secret runs suppress evidence and require AI and
              recovery off.
            </p>
          )}
          {verb === "vision" && (
            <label>
              Prompt
              <input name="value" autoFocus required pattern=".*\S.*" />
            </label>
          )}
          {error && <p role="alert">{error}</p>}
          <footer>
            {picked && <span className={css.draft}>Draft only</span>}
            <Button onClick={close}>Cancel</Button>
            <Button variant="primary" type="submit">
              Add step
            </Button>
          </footer>
        </form>
      )}
    </dialog>
  );
}
