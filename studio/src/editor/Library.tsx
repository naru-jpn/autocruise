import { createContext, useContext, useState, useRef } from "react";
import { Plus } from "lucide-react";
import { stringify } from "yaml";
import type { Schema } from "../api/client";
import type { DocumentStore } from "../documents/session";
import { extensions } from "./extensions";
import { Button, IconButton } from "../components/ui/Controls";
import css from "./Steps.module.css";

type Catalog = {
  project?: Schema["ProjectInfo"];
  entries: Schema["Entry"][];
  store: DocumentStore;
  open: (path: string) => void;
};
export const Library = createContext<Catalog | undefined>(undefined);
type Kind = "flow" | "handler" | "scenario";
export function references(lib: Catalog | undefined, kind: Kind) {
  const prefix =
    (kind === "scenario"
      ? lib?.project?.scenarios_dir
      : kind === "flow"
        ? lib?.project?.flows_dir
        : lib?.project?.handlers_dir) + "/";
  return (lib?.entries ?? [])
    .filter((f) => f.kind === kind && f.path.startsWith(prefix))
    .map((f) => ({
      path: f.path,
      name: f.path.slice(prefix.length).replace(/\.(yaml|yml|json)$/, ""),
    }));
}

export function NewDefinition({ target, labeled }: { target?: Record<string, unknown>; labeled?: boolean }) {
  const lib = useContext(Library);
  const ref = useRef<HTMLDialogElement>(null);
  const [kind, set] = useState<Kind>(target ? "handler" : "flow");
  const [error, warn] = useState("");
  if (!lib?.project) return null;
  const dir =
    kind === "scenario"
      ? lib.project.scenarios_dir
      : kind === "flow"
        ? lib.project.flows_dir
        : lib.project.handlers_dir;
  function show() {
    warn("");
    set(target ? "handler" : "scenario");
    ref.current?.querySelector("form")?.reset();
    ref.current?.showModal();
  }
  return (
    <>
      {target ? (
        <Button variant="quiet" onClick={show}>
          Create handler…
        </Button>
      ) : labeled ? (
        <Button onClick={show}>New scenario</Button>
      ) : (
        <IconButton label="New scenario, flow or handler" onClick={show}>
          <Plus />
        </IconButton>
      )}
      <dialog
        ref={ref}
        className={css.dialog}
        aria-label="New definition"
        onKeyDown={(e) => e.stopPropagation()}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            const name = String(form.get("ref")).trim();
            if (!/^[\p{L}\p{N}_-]+(?:\/[\p{L}\p{N}_-]+)*$/u.test(name))
              return warn("Use a name without an extension.");
            const path = dir + "/" + name + ".yaml";
            if (lib.store.sessions.has(path) || references(lib, kind).some((r) => r.name === name))
              return warn("This name is already in use.");
            const source = stringify({
              name: String(form.get("title")).trim() || name,
              ...(kind === "handler" ? { when: { visible: target ?? { id: String(form.get("id")) } } } : {}),
              steps: [],
            });
            const doc: Schema["Document"] = {
              path,
              kind,
              format: "yaml",
              revision: "",
              source,
              diagnostics: [],
              step_count: null,
              name: null,
            };
            lib.store.receive(doc, extensions(doc));
            ref.current?.close();
            e.currentTarget.reset();
            lib.open(path);
          }}
        >
          <header>
            <strong>New {kind}</strong> {dir}/
          </header>
          {!target && (
            <label>
              Kind
              <select value={kind} onChange={(e) => set(e.target.value as Kind)}>
                <option value="scenario">Scenario</option>
                <option value="flow">Flow</option>
                <option value="handler">Handler</option>
              </select>
            </label>
          )}
          <label>
            File name
            <input
              autoFocus
              required
              name="ref"
              placeholder={
                kind === "scenario" ? "favorites" : kind === "flow" ? "auth/sign_in" : "announcement"
              }
            />
          </label>
          <label>
            Title
            <input name="title" />
          </label>
          {kind === "handler" &&
            (target ? (
              <p>
                When visible · <code>{JSON.stringify(target)}</code>
              </p>
            ) : (
              <label>
                Visible ID
                <input required name="id" />
              </label>
            ))}
          <p>
            Starts as a draft. Save to create the file.
            {kind === "handler" && " Enable separately in scenario settings."}
          </p>
          {error && <p role="alert">{error}</p>}
          <footer>
            <Button onClick={() => ref.current?.close()}>Cancel</Button>
            <Button variant="primary" type="submit">
              Create draft
            </Button>
          </footer>
        </form>
      </dialog>
    </>
  );
}
