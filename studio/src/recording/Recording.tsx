import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowDownUp, Circle, Pointer, Square, TriangleAlert } from "lucide-react";
import { Button } from "../components/ui/Controls";
import type { Steps } from "../editor/useSteps";
import type { useInspector } from "../api/inspector";
import { useControl } from "../app/useControl";
import { Review } from "../app/Problems";
import type { DocumentSession, Issue } from "../documents/session";
import { title } from "../documents/outline";
import { Recorder } from "./recorder";
import css from "./Recording.module.css";
import rows from "../editor/Steps.module.css";

const stores = new WeakMap<DocumentSession, Recorder>();
export function useRecording(
  steps: Steps | undefined,
  state: ReturnType<typeof useInspector>,
  reveal: () => void,
  openProperties: () => void,
) {
  const doc = steps?.doc.base.kind === "scenario" ? steps.doc : undefined;
  if (doc && !stores.has(doc)) stores.set(doc, new Recorder(doc, steps!.changed));
  const r = doc ? stores.get(doc) : undefined;
  const control = useControl(
    state,
    (...args) => (r?.grant ? r.prepare(state, ...args) : undefined),
    !!r?.busy || !!(r?.grant && r.saving),
  );
  const [message, notify] = useState("");
  const [ready, setReady] = useState(false);
  const previous = useRef(false);
  useEffect(() => {
    if (!r) return;
    const leave = () => {
      if (r.grant) {
        r.stop();
        control.stop();
      }
      r.evidence.clear();
    };
    window.addEventListener("pagehide", leave);
    return () => window.removeEventListener("pagehide", leave);
  }, [r]);
  useLayoutEffect(() => {
    if (previous.current && !r?.grant && control.wanted) control.stop();
    previous.current = !!r?.grant;
  });
  useEffect(() => {
    if (r?.loading) void r.load();
  }, [r]);
  useLayoutEffect(() => {
    notify("");
    return () => {
      if (r?.grant) {
        r.stop();
        control.stop();
      }
    };
  }, [r]);
  useLayoutEffect(() => {
    r?.sync();
  }, [r, doc?.version, doc?.base.revision]);
  useLayoutEffect(() => {
    if (!r?.grant) return;
    if (
      state.selectionGrant !== r.grant ||
      state.unavailable ||
      state.session ||
      control.warning ||
      doc?.conflict ||
      document.hidden ||
      (!ready && !control.wanted)
    ) {
      r.stop();
      control.stop();
      notify("Recording stopped. Check the device before continuing.");
    } else if (control.active) setReady(true);
  });
  useEffect(() => {
    if (!r?.grant || !control.active || state.demo) return;
    const timer = setInterval(() => {
      if (r.grant && !r.busy) void r.buffer.tick(state);
    }, 140);
    return () => {
      clearInterval(timer);
      r.buffer.clear();
    };
  }, [r, r?.grant, control.active, state.controlGrant]);
  function start(at = steps?.rows.length ?? 0) {
    if (!r || !steps || r.busy || r.restore || r.error || r.loading || r.doc.conflict || r.doc.saving) return;
    if (
      !state.controlGrant ||
      state.connecting ||
      control.review ||
      (!state.demo && typeof VideoDecoder === "undefined")
    ) {
      notify(
        state.device
          ? "Resume live or check the device in Inspector."
          : "Select a device, then choose Record.",
      );
      reveal();
      return;
    }
    steps.mode(false);
    if (!steps.v.model) return;
    notify("");
    setReady(control.active);
    r.start(state.controlGrant, at);
    control.begin();
    reveal();
  }
  function stop() {
    r?.stop();
    control.stop();
    notify("Recording stopped. Review and save your changes.");
  }
  return {
    r,
    control,
    deviceToolbar: state.visible && !!state.device && !state.session && !!steps?.model,
    start,
    stop,
    message,
    steps,
    show: (item: Issue) => {
      if (!r || !steps) return;
      r.focus = item.key;
      steps.mode(false);
      openProperties();
      r.changed();
    },
  };
}
type Recording = ReturnType<typeof useRecording>;
export const RecordingContext = createContext<Recording | null>(null);

export function RecordButton() {
  const ctx = useContext(RecordingContext);
  if (!ctx?.r) return null;
  const { r, start, stop, control, steps } = ctx;
  const n = r.doc.pending.length;
  return (
    <>
      {r.grant ? (
        <>
          <strong role="status">
            <Circle className={css.dot} />
            {control.active ? "Recording" : control.wanted ? "Starting…" : "Recording · Inspect"}
          </strong>
          <span>
            {r.count} {r.count === 1 ? "action" : "actions"}
          </span>
          <Button onClick={stop}>
            <Square />
            Stop
          </Button>
        </>
      ) : ctx.deviceToolbar ? null : (
        <Button
          disabled={
            !!(r.loading || r.error || r.restore || r.busy || r.doc.saving || r.doc.conflict || !steps?.model)
          }
          title="Enable device control and record at the end"
          onClick={() => start()}
        >
          <Circle className={css.dot} />
          {steps?.rows.length ? "Record after step " + steps.rows.length : "Record"}
        </Button>
      )}
      {!r.grant && !r.busy && r.resumeVersion === r.doc.version && r.at < (steps?.rows.length ?? 0) && (
        <Button variant="quiet" onClick={() => start(r.at)}>
          Continue after {r.at}
        </Button>
      )}
      {n > 0 && (
        <Button variant="quiet" className={css.warning} onClick={() => ctx.show(r.doc.pending[0]!)}>
          <TriangleAlert />
          {n} {n === 1 ? "needs" : "need"} review
        </Button>
      )}
    </>
  );
}

export function RecordingNotice() {
  const ctx = useContext(RecordingContext);
  if (!ctx?.r) return null;
  const { r, message } = ctx;
  const saved = r.restore;
  const same = saved?.revision === r.doc.base.revision && (!r.doc.dirty || !r.doc.base.revision);
  if (saved)
    return (
      <div className={css.notice}>
        {same
          ? "A recording draft is available."
          : "The file has changed. Compare the recovered source before discarding."}
        {same ? (
          <Button onClick={() => r.recover(true)}>Restore draft</Button>
        ) : (
          <details>
            <summary>Recovered source</summary>
            <pre>{saved.source}</pre>
            {saved.pending.length} unresolved actions
          </details>
        )}
        <Button
          onClick={() => {
            if (confirm("Delete this recovery copy?")) r.recover(false);
          }}
        >
          Discard copy
        </Button>
      </div>
    );
  if (r.error || (message && (r.doc.dirty || !r.count)))
    return (
      <div role="status" className={css.notice}>
        {r.error || message}
      </div>
    );
  return null;
}

export function RecordingOutline({ r, steps }: { r: Recorder; steps: Steps }) {
  const ctx = useContext(RecordingContext)!;
  const marker = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  useLayoutEffect(() => {
    if (follow.current) marker.current?.scrollIntoView({ block: "nearest" });
  }, [r.at, r.count, r.busy]);
  function gap(i: number) {
    return (
      <div key={"gap" + i}>
        {r.doc.pending
          .filter((item) => item.at === i)
          .map((item, j) => (
            <div className={rows.row} data-selected={item === r.selected} key={item.key}>
              <button className={rows.step} onClick={() => ctx.show(item)}>
                <span className={rows.num}>{i + j + 1 + r.doc.pending.filter((p) => p.at < i).length}</span>
                <TriangleAlert className={css.warning} />
                <span className={rows.verb}>{item.swipe ? "Swipe" : "Tap"}</span>
                <span className={rows.summary}>
                  {reasons[item.reason]}
                  <code>Needs review</code>
                </span>
              </button>
            </div>
          ))}
        {(r.grant || r.busy) && r.at === i && (
          <div ref={marker} className={css.marker}>
            <Circle className={css.dot} />
            {r.busy ? "Recording action…" : "Recording here"}
          </div>
        )}
      </div>
    );
  }
  return (
    <div
      className={rows.list}
      onScroll={(e) => {
        if (!marker.current) return;
        const b = e.currentTarget.getBoundingClientRect(),
          m = marker.current.getBoundingClientRect();
        follow.current = m.top >= b.top && m.bottom <= b.bottom;
      }}
    >
      {steps.rows.map((row, i) => [
        gap(i),
        <div key={"step" + i} className={rows.row}>
          <div className={rows.step}>
            <span className={rows.num}>{i + 1 + r.doc.pending.filter((p) => p.at <= i).length}</span>
            <span className={rows.verb}>
              {row.verb === "swipe" ? <ArrowDownUp /> : row.verb === "tap" ? <Pointer /> : null}
              {title(row.verb)}
            </span>
            <span className={rows.summary}>
              <span>{row.primary}</span>
              <code>{row.detail}</code>
            </span>
          </div>
        </div>,
      ])}
      {gap(steps.rows.length)}
      {r.grant && (
        <Button
          variant="quiet"
          onClick={() => {
            follow.current = true;
            marker.current?.scrollIntoView({ block: "nearest" });
          }}
        >
          Show insertion point
        </Button>
      )}
    </div>
  );
}
const reasons = {
  unknown: "Input outcome unknown",
  missing: "No matching pre-action snapshot",
  stale: "Screen changed",
  ambiguous: "Overlapping targets",
  unmatched: "No clear target",
  position: "Check the target and tap position",
};
export function RecordingProperties({ r }: { r: Recorder }) {
  const item = r.selected;
  const [choice, choose] = useState("");
  const [value, enter] = useState("");
  const [usePoint, toggle] = useState(false);
  const review = useContext(Review);
  if (!item)
    return (
      <div className={css.notice}>
        Select a pending action to review it. Use Inspect to add an expectation.
      </div>
    );
  const ev = r.evidence.get(item.key),
    pending = r.doc.pending;
  const option = choice !== "" ? ev?.choices[Number(choice)] : undefined;
  const index = pending.indexOf(item);
  function apply() {
    const target =
      choice === "id"
        ? { id: value.trim() }
        : choice === "point"
          ? { point: { x: item!.x, y: item!.y }, reason: "missing_id" }
          : { ...option?.target, ...(usePoint && option?.at ? { at: option.at } : {}) };
    r.review(item!, item!.swipe ? { swipe: item!.swipe } : { tap: target });
  }
  return (
    <div className={css.review}>
      <div>
        {ev ? (
          <div className={css.shot}>
            <img src={ev.image} alt="Recorded screen" />
            <span style={{ left: ev.left * 100 + "%", top: ev.top * 100 + "%" }} />
          </div>
        ) : (
          "Recorded screen unavailable"
        )}
      </div>
      <div className={css.fields}>
        <div className={css.line}>
          <strong>{reasons[item.reason]}</strong>
          {pending.length > 1 && (
            <Button
              variant="quiet"
              onClick={() => {
                r.focus = pending[(index + 1) % pending.length]!.key;
                r.changed();
              }}
            >
              Next · {index + 1}/{pending.length}
            </Button>
          )}
        </div>
        {item.reason === "unknown" && <span>Check the device. Applying only edits the scenario.</span>}
        {item.swipe ? (
          <code>{JSON.stringify(item.swipe)}</code>
        ) : (
          <>
            {ev?.choices.map((c, i) => (
              <label key={i}>
                <input
                  type="radio"
                  checked={choice === String(i)}
                  onChange={() => {
                    choose(String(i));
                    toggle(false);
                  }}
                />
                {c.label}
              </label>
            ))}
            {choice !== "" && option?.at && (
              <label>
                <input type="checkbox" checked={usePoint} onChange={(e) => toggle(e.target.checked)} />
                Use recorded position inside target
              </label>
            )}
            <div className={css.line}>
              <label>
                <input type="radio" checked={choice === "id"} onChange={() => choose("id")} />
                Element ID
              </label>
              <input
                aria-label="Target ID"
                value={value}
                onFocus={() => choose("id")}
                onChange={(e) => enter(e.target.value)}
              />
            </div>
            <label>
              <input type="radio" checked={choice === "point"} onChange={() => choose("point")} />
              Use coordinates ({item.x}, {item.y})
            </label>
          </>
        )}
        <div className={css.line}>
          <Button variant="quiet" disabled={r.busy} onClick={() => r.review(item)}>
            Discard action
          </Button>
          <Button
            onClick={() => {
              r.focus = "";
              r.changed();
              review.inspect();
            }}
          >
            Later
          </Button>
          <Button
            variant="primary"
            disabled={r.busy || (!item.swipe && (!choice || (choice === "id" && !value.trim())))}
            onClick={apply}
          >
            Apply
          </Button>
        </div>
      </div>
    </div>
  );
}
