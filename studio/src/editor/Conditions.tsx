import { Marker } from "../app/Problems";
import { Button } from "../components/ui/Controls";
import { combine, conditionKey, kinds, replaceCondition } from "../documents/conditions";
import { map, str, type Mapping } from "../documents/structure";
import { title } from "../documents/outline";
import { Field } from "./Field";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

const defaults: Mapping = {
  visible: { id: "" },
  hidden: { id: "" },
  app: "",
  min_elements: 1,
  audio: { active: true },
  layout: { not_blank: true },
};
function summary(child: Mapping) {
  const kind = conditionKey(child) ?? "";
  const content = child[kind];
  const detail = Array.isArray(content)
    ? content.length + " conditions"
    : typeof content === "object"
      ? Object.entries(map(content))
          .map(([k, v]) => k + " · " + String(v))
          .join(", ")
      : String(content);
  return title(kind.replaceAll("_", " ")) + "　" + detail;
}

function Condition({
  path,
  value,
  save,
}: {
  path: (string | number)[];
  value: Mapping;
  save: (next: Mapping) => void;
}) {
  const kind = conditionKey(value) ?? "";
  const content = value[kind];
  const children = Array.isArray(content) ? content.map(map) : [];
  const group = kind === "all" || kind === "any";
  const fields = map(content);
  const keys =
    kind === "audio"
      ? ["active", "min_rms_db", "max_rms_db", "max_silent_ratio", "max_clipping_ratio", "save_clip"]
      : kind === "layout"
        ? ["not_blank", "no_overlap", "no_offscreen", "max_overlap_ratio"]
        : ["id", "text", "contains", "role", "selector", "index"];
  const set = (v: unknown) => save(replaceCondition(value, { [kind]: v }));
  const setField = (k: string, v?: unknown) => {
    const updated = { ...fields, [k]: v };
    if (v === undefined) delete updated[k];
    set(updated);
  };
  function change(next: string) {
    if (next === "all" || next === "any")
      save(
        replaceCondition(value, {
          [next]: group ? children : [kind ? { [kind]: content } : { visible: { id: "" } }],
        }),
      );
    else if (["hidden", "visible"].includes(kind) && ["hidden", "visible"].includes(next))
      save(replaceCondition(value, { [next]: content }));
    else if (!kind || confirm("Replace this condition? You can undo the change."))
      save(replaceCondition(value, { [next]: defaults[next] }));
  }
  return (
    <div className={css.condition}>
      <label>
        Match
        <select value={kind} onChange={(e) => change(e.target.value)}>
          {!kind && (
            <option disabled value="">
              Choose condition
            </option>
          )}
          {kinds.map((k) => (
            <option key={k} value={k}>
              {title(k.replaceAll("_", " "))}
            </option>
          ))}
        </select>
      </label>
      {group ? (
        <>
          {children.map((child, i) => (
            <details className={css.child} key={i} open={JSON.stringify(child).includes(':""')}>
              <summary>
                {summary(child)}
                <Marker prefix={[...path, kind, i]} />
              </summary>
              <div className={css.line}>
                Condition {i + 1}
                <Button
                  variant="quiet"
                  aria-label="Move condition up"
                  disabled={!i}
                  onClick={() => {
                    const list = [...children];
                    list.splice(i, 1);
                    list.splice(i - 1, 0, child);
                    set(list);
                  }}
                >
                  ↑
                </Button>
                <Button
                  variant="quiet"
                  aria-label="Remove condition"
                  disabled={children.length === 1}
                  onClick={() => set(children.filter((_, j) => j !== i))}
                >
                  ×
                </Button>
              </div>
              <Condition
                path={[...path, kind, i]}
                value={child}
                save={(v) => set(children.map((c, j) => (j === i ? v : c)))}
              />
            </details>
          ))}
          {children.length === 1 && (
            <Button onClick={() => save(replaceCondition(value, children[0]!))}>Ungroup</Button>
          )}
        </>
      ) : kind === "app" || kind === "min_elements" ? (
        <Field
          label={kind === "app" ? "App" : "Minimum"}
          value={String(content)}
          save={(v) => set(kind === "app" ? v : Number(v))}
        />
      ) : (
        <>
          {Object.keys(fields).map((key) => (
            <div key={key} className={css.line}>
              {typeof fields[key] === "boolean" ? (
                <label>
                  {key}
                  <input
                    type="checkbox"
                    checked={!!fields[key]}
                    onChange={(e) => setField(key, e.target.checked)}
                  />
                </label>
              ) : (
                <Field
                  field={[...path, kind, key]}
                  label={key === "id" ? "ID" : key}
                  value={String(fields[key])}
                  save={(v) => setField(key, typeof fields[key] === "number" ? Number(v) : v)}
                />
              )}
              <Button
                variant="quiet"
                aria-label={"Remove " + key}
                disabled={Object.keys(fields).length === 1}
                onClick={() => setField(key)}
              >
                ×
              </Button>
            </div>
          ))}
          <label>
            Add field
            <select
              value=""
              onChange={(e) => {
                const key = e.target.value;
                setField(
                  key,
                  ["active", "save_clip", "not_blank", "no_overlap", "no_offscreen"].includes(key)
                    ? true
                    : key === "max_overlap_ratio"
                      ? 0.45
                      : kind === "audio" || key === "index"
                        ? 0
                        : "",
                );
              }}
            >
              <option disabled value="">
                Choose…
              </option>
              {keys
                .filter((k) => !Object.hasOwn(fields, k))
                .map((k) => (
                  <option key={k}>{k}</option>
                ))}
            </select>
          </label>
        </>
      )}
      <div className={css.line}>
        <Button variant="quiet" onClick={() => save(combine(value, { visible: { id: "" } }))}>
          + Add condition
        </Button>
        {group && (
          <Button variant="quiet" onClick={() => set([...children, { any: [{ visible: { id: "" } }] }])}>
            + Add group
          </Button>
        )}
      </div>
    </div>
  );
}

export function Expect({ steps }: { steps: Steps }) {
  const value = map(steps.current?.node.get("expect", true)?.toJSON());
  function save(expect: Mapping) {
    steps.patch({ expect }, steps.index);
  }
  return (
    <>
      <Condition path={["steps", steps.index!, "expect"]} value={value} save={save} />
      {["for", "timeout"].map((key) => (
        <Field
          key={key}
          field={["steps", steps.index!, "expect", key]}
          label={title(key)}
          value={str(value[key])}
          hint={key === "for" ? "Continuous match · e.g. 2s" : "Default"}
          save={(v) => {
            const updated = { ...value, [key]: v };
            if (!v) delete updated[key];
            save(updated);
          }}
        />
      ))}
    </>
  );
}

export function Handler({ steps }: { steps: Steps }) {
  const root = steps.model!.root;
  const fail = root.has("fail");
  return (
    <>
      <strong>When</strong>
      <Condition
        path={["when"]}
        value={map(root.get("when", true)?.toJSON())}
        save={(when) => steps.patch({ when })}
      />
      <label>
        Then
        <select
          value={fail ? "fail" : "handle"}
          onChange={() => {
            if (
              !fail &&
              steps.rows.length &&
              !confirm("Replace the handler steps with a failure message? You can undo the change.")
            )
              return;
            steps.patch(
              fail
                ? { fail: undefined, steps: [] }
                : { steps: undefined, fail: steps.model!.name || "Unexpected interruption" },
            );
          }}
        >
          <option value="handle">Handle and continue</option>
          <option value="fail">Fail the scenario</option>
        </select>
      </label>
      {fail && (
        <Field
          label="Message"
          value={str(root.get("fail"))}
          save={(message) => steps.patch({ fail: message })}
        />
      )}
      <Field
        field={["limit"]}
        label="Limit"
        value={String(root.get("limit") ?? "")}
        hint="3"
        save={(v) => steps.patch({ limit: v ? Number(v) : undefined })}
      />
      <Field
        field={["timeout"]}
        label="Timeout"
        value={str(root.get("timeout"))}
        hint="5s"
        save={(v) => steps.patch({ timeout: v || undefined })}
      />
    </>
  );
}
