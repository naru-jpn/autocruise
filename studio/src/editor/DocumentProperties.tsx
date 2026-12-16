import { Marker } from "../app/Problems";
import { Handler } from "./Conditions";
import { Field } from "./Field";
import { useContext } from "react";
import { Button } from "../components/ui/Controls";
import { map, str, type Mapping } from "../documents/structure";
import { Library, references } from "./Library";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

export function variables(steps: Steps) {
  const key = steps.doc.base.kind === "flow" ? "inputs" : "vars";
  return Object.keys(map(steps.model?.root.get(key, true)?.toJSON()));
}

function Bindings({ steps, flow }: { steps: Steps; flow: boolean }) {
  const key = flow ? "inputs" : "vars";
  const values = map(steps.model!.root.get(key, true)?.toJSON());
  const entries = Object.entries(values);
  function set(name: string, value?: unknown) {
    const next = { ...values, [name]: value };
    if (value === undefined) delete next[name];
    steps.patch({ [key]: Object.keys(next).length ? next : undefined });
  }
  return (
    <details>
      <summary>
        {flow ? "Inputs" : "Variables"} · {entries.length}
        <Marker prefix={[key]} />
      </summary>
      {entries.map(([name, value]) => {
        const input = map(value);
        return (
          <div key={name} className={css.line}>
            <Field
              field={[key, name]}
              label={name}
              hint={flow ? "Default" : "Value"}
              value={str(flow ? input.default : value)}
              save={(v) => set(name, flow ? { ...input, default: v } : v)}
            />
            {flow && (
              <label>
                <input
                  type="checkbox"
                  checked={!!input.required}
                  onChange={(e) => set(name, { ...input, required: e.target.checked })}
                />
                Required
              </label>
            )}
            <Button aria-label={"Remove " + name} variant="quiet" onClick={() => set(name)}>
              ×
            </Button>
          </div>
        );
      })}
      <form
        className={css.line}
        onSubmit={(e) => {
          e.preventDefault();
          const name = String(new FormData(e.currentTarget).get("key"));
          if (Object.hasOwn(values, name)) return steps.fail("This name is already in use.");
          set(name, flow ? { required: true } : "");
          e.currentTarget.reset();
        }}
      >
        <input
          required
          name="key"
          aria-label={flow ? "Input name" : "Variable name"}
          pattern="[A-Za-z0-9_]+"
          placeholder="Name"
        />
        <Button type="submit">{flow ? "Add input" : "Add variable"}</Button>
      </form>
      {!flow && <p>Use Secret on a Type step for sensitive values.</p>}
    </details>
  );
}

function Handlers({ steps }: { steps: Steps }) {
  const lib = useContext(Library);
  const refs = references(lib, "handler");
  const own = steps.model!.root.get("handlers", true)?.toJSON();
  const names: string[] = Array.isArray(own)
    ? own.filter((name) => typeof name === "string")
    : (lib?.project?.handlers ?? []);
  const mode = own == null ? "inherit" : names.length ? "custom" : "off";
  const save = (handlers?: string[]) => steps.patch({ handlers });
  const available = refs.filter((r) => !names.includes(r.name));
  return (
    <details>
      <summary>
        Handlers · {mode === "inherit" ? "Inherited" : mode === "off" ? "Disabled" : names.length}
        <Marker prefix={["handlers"]} />
      </summary>
      <label>
        Policy
        <select
          value={mode}
          onChange={(e) =>
            save(e.target.value === "inherit" ? undefined : e.target.value === "off" ? [] : names)
          }
        >
          <option value="inherit">Inherit</option>
          <option value="custom" disabled={!names.length}>
            Custom
          </option>
          <option value="off">Disabled</option>
        </select>
      </label>
      {mode === "inherit" && (
        <p>Project defaults · {lib?.project?.profile}. Suite and profile settings can override this list.</p>
      )}
      {names.map((name, i) => {
        const ref = refs.find((r) => r.name === name);
        return (
          <div key={i} className={css.line}>
            <Button variant="quiet" disabled={!ref} onClick={() => ref && lib?.open(ref.path)}>
              {i + 1} · {name}
            </Button>
            {mode === "custom" && (
              <>
                <Button
                  disabled={!i}
                  aria-label={"Move " + name + " up"}
                  onClick={() => {
                    const next = [...names];
                    next.splice(i, 1);
                    next.splice(i - 1, 0, name);
                    save(next);
                  }}
                >
                  ↑
                </Button>
                <Button aria-label={"Remove " + name} onClick={() => save(names.filter((_, j) => j !== i))}>
                  ×
                </Button>
              </>
            )}
          </div>
        );
      })}
      {mode !== "custom" && available.length > 0 && (
        <p>Adding a handler creates a custom list for this scenario.</p>
      )}
      {available.length > 0 && (
        <label>
          Add
          <select value="" onChange={(e) => save([...names, e.target.value])}>
            <option disabled value="">
              Choose handler…
            </option>
            {available.map((r) => (
              <option key={r.path}>{r.name}</option>
            ))}
          </select>
        </label>
      )}
    </details>
  );
}

export function DocumentProperties({ steps }: { steps: Steps }) {
  const lib = useContext(Library);
  const kind = steps.doc.base.kind;
  const root = steps.model!.root;
  const setup = map(root.get("setup", true)?.toJSON());
  function configure(change: Mapping) {
    const result = Object.fromEntries(
      Object.entries({ ...setup, ...change }).filter(([, v]) => v !== undefined),
    );
    steps.patch({ setup: Object.keys(result).length ? result : undefined });
  }
  return (
    <div className={css.props}>
      <header>
        <strong>{kind[0]!.toUpperCase() + kind.slice(1)}</strong>
        <Button variant="quiet" onClick={() => steps.mode(true)}>
          Show source
        </Button>
      </header>
      <Field field={["name"]} label="Name" value={steps.model!.name} save={(name) => steps.patch({ name })} />
      {kind === "scenario" && (
        <>
          <Field
            field={["app"]}
            label="App"
            value={str(root.get("app"))}
            hint={lib?.project?.app ? "Inherit · " + lib.project.app : "Inherit"}
            save={(app) => steps.patch({ app: app || undefined })}
          />
          <label>
            Platform
            <select
              value={str(root.get("platform"))}
              onChange={(e) => steps.patch({ platform: e.target.value || undefined })}
            >
              <option value="">Any</option>
              <option value="ios">iOS</option>
              <option value="android">Android</option>
            </select>
          </label>
          <details>
            <summary>
              Setup
              <Marker prefix={["setup"]} />
            </summary>
            <label>
              Relaunch
              <input
                type="checkbox"
                checked={!!setup.relaunch}
                onChange={(e) => configure({ relaunch: e.target.checked })}
              />
            </label>
            <Field
              field={["setup", "open_url"]}
              label="Open URL"
              value={str(setup.open_url)}
              save={(open_url) => configure({ open_url: open_url || undefined })}
            />
          </details>
        </>
      )}
      {kind === "handler" && <Handler steps={steps} />}
      {kind !== "handler" && <Bindings steps={steps} flow={kind === "flow"} />}
      {kind === "scenario" && <Handlers steps={steps} />}
    </div>
  );
}
