import { StepReview, StepMark } from "../app/StepReview";
import { RecordingContext } from "../recording/Recording";
import { Review } from "../app/Problems";
import { atFile, rank, stepOf } from "../documents/diagnostics";
import { useContext } from "react";
import { Preview, flowName } from "./Flows";
import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  ArrowDownUp,
  ArrowLeft,
  CheckCircle2,
  Clock3,
  Crosshair,
  Ellipsis,
  Eye,
  GripVertical,
  Pencil,
  Plus,
  Pointer,
  Type,
  Workflow,
} from "lucide-react";
import { Button, IconButton, Menu, MenuItem } from "../components/ui/Controls";
import { clipboard, title, type Step } from "../documents/outline";
import { AddStep } from "./AddStep";
import { intentField, Value } from "./StepFields";
import type { Steps } from "./useSteps";
import css from "./Steps.module.css";

const icons = {
  tap: Pointer,
  type: Type,
  expect: CheckCircle2,
  scroll: ArrowDownUp,
  swipe: ArrowDownUp,
  back: ArrowLeft,
  include: Workflow,
  vision: Eye,
};

export function StepsEditor({ steps }: { steps: Steps }) {
  const recording = useContext(RecordingContext);
  const review = useContext(Review);
  const { v, rows, model, changed, select, run } = steps;
  const ref = useRef<HTMLDivElement>(null);
  const [opened, expand] = useState<Step>();
  const expanded = opened ? rows.indexOf(opened) : -1;
  const [adding, add] = useState<number>();
  const [editing, edit] = useState<number>();
  const [drop, mark] = useState<number>();
  const drag = useRef(false);
  // Outline rows have a fixed height. Keep a buffer above and below the viewport.
  const [windowStart, setWindowStart] = useState(0);
  const [windowSize, setWindowSize] = useState(48);
  const position = useContext(StepReview);
  const virtual = rows.length > 120;
  const first = virtual ? Math.min(windowStart, Math.max(0, rows.length - windowSize)) : 0;
  const end = virtual ? Math.min(first + windowSize, rows.length) : rows.length;
  const visible = rows.slice(first, end);
  const spacer = (start: number, stop: number) =>
    50 * (stop - start) +
    (expanded >= start && expanded < stop ? 190 : 0) +
    (v.insertion != null && v.insertion >= start && v.insertion < stop ? 32 : 0);
  const at = v.insertion ?? rows.length;
  function focus(i: number) {
    const node = ref.current?.querySelector<HTMLButtonElement>('[data-row="' + i + '"]');
    if (!node && ref.current && i >= 0 && i < v.model!.rows.length) {
      ref.current.scrollTop = Math.max(0, 50 * i - ref.current.clientHeight / 2);
      setWindowStart(Math.max(0, i - Math.floor(windowSize / 2)));
      requestAnimationFrame(() =>
        ref.current
          ?.querySelector<HTMLButtonElement>('[data-row="' + i + '"]')
          ?.focus({ preventScroll: true }),
      );
      return;
    }
    if (!node) ref.current?.querySelector<HTMLButtonElement>("[data-add]")?.focus();
    node?.focus({ preventScroll: true });
    node?.scrollIntoView({ block: "nearest" });
  }
  function restore() {
    requestAnimationFrame(() => focus(v.selected[0] ?? 0));
  }
  useLayoutEffect(() => {
    const el = ref.current!;
    el.scrollTop = v.scroll;
    let height = el.clientHeight;
    const observer = new ResizeObserver(() => {
      setWindowSize(Math.ceil(el.clientHeight / 50) + 28);
      if (el.clientHeight < height && v.selected.length === 1) {
        const selected = el.querySelector('[data-row="' + v.selected[0] + '"]');
        const bottom = selected?.getBoundingClientRect().bottom;
        const top = el.getBoundingClientRect().top;
        if (bottom && bottom <= top + height && bottom > top + el.clientHeight) {
          selected?.scrollIntoView({ block: "nearest" });
        }
      }
      height = el.clientHeight;
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      v.scroll = el.scrollTop;
    };
  }, [v]);
  useLayoutEffect(() => {
    if (v.selected.length === 1) {
      if (virtual && (v.selected[0]! < first || v.selected[0]! >= end) && ref.current) {
        ref.current.scrollTop = Math.max(0, 50 * v.selected[0]! - ref.current.clientHeight / 2);
        setWindowStart(Math.max(0, v.selected[0]! - Math.floor(windowSize / 2)));
      }
      ref.current?.querySelector('[data-row="' + v.selected[0] + '"]')?.scrollIntoView({ block: "nearest" });
    }
  }, [v.version, v.selected]);
  useLayoutEffect(() => {
    const i = position?.index;
    if (i == null || i < 0 || !ref.current) return;
    const node = ref.current.querySelector('[data-row="' + i + '"]');
    if (node) node.scrollIntoView({ block: "nearest" });
    else if (virtual) {
      ref.current.scrollTop = Math.max(0, 50 * i - ref.current.clientHeight / 2);
      setWindowStart(Math.max(0, i - Math.floor(windowSize / 2)));
    }
  }, [position?.index, position?.event.state]);
  if (!model) return null;
  function duplicate() {
    run(() =>
      steps.insert(
        v.selected.map((i) => rows[i]!),
        v.selected.at(-1)! + 1,
      ),
    );
    restore();
  }
  function remove() {
    run(steps.remove);
    restore();
  }
  function point(i?: number) {
    v.insertion = i;
    changed();
  }
  function keys(e: KeyboardEvent, i: number) {
    if (e.defaultPrevented || e.nativeEvent.isComposing) return;
    const k = e.key.toLowerCase(),
      mod = e.metaKey || e.ctrlKey;
    const delta = k === "arrowup" ? -1 : 1;
    if (mod && k === "a") {
      v.selected = rows.map((_, i) => i);
      changed();
    } else if (mod && k === "d" && v.selected.length) duplicate();
    else if (mod && k === "z") {
      steps.history(!e.shiftKey);
      restore();
    } else if (k === "arrowup" || k === "arrowdown") {
      if (e.altKey && v.selected.length) {
        const pos = delta < 0 ? v.selected[0]! - 1 : v.selected.at(-1)! + 2;
        if (pos >= 0 && pos <= rows.length) {
          run(() => steps.move(pos));
          restore();
        }
      } else {
        const next = Math.min(rows.length - 1, Math.max(0, i + delta));
        select(next, e.shiftKey);
        if (!e.shiftKey) position?.select(next);
        focus(next);
      }
    } else if (k === "home" || k === "end") {
      const next = k === "home" ? 0 : rows.length - 1;
      select(next, e.shiftKey);
      if (!e.shiftKey) position?.select(next);
      focus(next);
    } else if (k === "/" || (k === "enter" && e.shiftKey)) add(k === "/" ? at : i + 1);
    else if (k === "enter" || k === "f2") {
      select(i);
      if (k === "f2") edit(i);
      else review.properties();
    } else if (k === "escape") {
      if (v.selected.length > 1) select(i);
      else if (v.insertion != null) point();
      else {
        v.selected = [];
        changed();
      }
    } else if (["delete", "backspace"].includes(k) && v.selected.length) remove();
    else return;
    e.preventDefault();
  }
  function copy(e: React.ClipboardEvent, cut = false) {
    if (
      !model ||
      !v.selected.length ||
      !(e.target as HTMLElement).closest("[data-row]") ||
      !window.getSelection()?.isCollapsed
    )
      return;
    e.clipboardData.setData("text/plain", clipboard(model, v.selected));
    e.preventDefault();
    if (cut) remove();
  }
  function slot(i: number) {
    return (
      <div className={css.slot} data-open={v.insertion === i} data-drop={drop === i}>
        <button
          aria-label={"Insert before step " + (i + 1)}
          onClick={() => {
            point(i);
            add(i);
          }}
        >
          <Plus />
          {v.insertion === i && "Insert here"}
        </button>
        {v.insertion === i && (
          <button onClick={() => point()} aria-label="Reset insertion point">
            ×
          </button>
        )}
      </div>
    );
  }
  return (
    <>
      <div
        onScroll={(e) => {
          if (virtual) setWindowStart(Math.max(0, Math.floor(e.currentTarget.scrollTop / 50) - 12));
        }}
        ref={ref}
        className={css.list}
        aria-label="Scenario steps"
        role="group"
        onCopy={(e) => copy(e)}
        onCut={(e) => copy(e, true)}
        onPaste={(e) => {
          if ((e.target as HTMLElement).matches("input,textarea,select")) return;
          e.preventDefault();
          void steps.pasteSteps(e.clipboardData.getData("text/plain"));
        }}
        onDragOver={(e) => {
          if (!drag.current) return;
          e.preventDefault();
          const list = e.currentTarget.getBoundingClientRect();
          if (e.clientY < list.top + 32) e.currentTarget.scrollTop -= 18;
          if (e.clientY > list.bottom - 32) e.currentTarget.scrollTop += 18;
          const item = (e.target as HTMLElement).closest<HTMLElement>("[data-index]");
          if (!item) {
            mark(rows.length);
            return;
          }
          const box = item.getBoundingClientRect();
          mark(Number(item.dataset.index) + (e.clientY > box.top + box.height / 2 ? 1 : 0));
        }}
        onDrop={(e) => {
          if (!drag.current) return;
          e.preventDefault();
          drag.current = false;
          if (drop != null) run(() => steps.move(drop));
          mark(undefined);
          restore();
        }}
      >
        {first > 0 && <div style={{ height: spacer(0, first) }} />}
        {visible.map((row, offset) => {
          const i = first + offset;
          const Icon = icons[row.verb],
            selected = v.selected.includes(i);
          const field = selected && editing === i ? intentField(row) : undefined;
          const issue = steps.doc.analysis?.diagnostics
            .filter((d) => {
              const site = atFile(d, steps.doc.base.path);
              return site && d.severity !== "info" && stepOf(site) === i;
            })
            .sort(rank)[0];
          const choose = () => {
            if (!selected) select(i);
          };
          return (
            <div key={i} data-index={i}>
              {slot(i)}
              <div className={css.row} data-selected={selected}>
                <span
                  className={css.grip}
                  draggable
                  aria-hidden
                  onDragStart={(e) => {
                    choose();
                    drag.current = true;
                    e.dataTransfer.effectAllowed = "move";
                    e.dataTransfer.setData("text/plain", clipboard(model, v.selected));
                  }}
                  onDragEnd={() => {
                    drag.current = false;
                    mark(undefined);
                  }}
                >
                  <GripVertical />
                </span>
                <button
                  className={css.step}
                  data-row={i}
                  aria-pressed={selected}
                  onKeyDown={(e) => keys(e, i)}
                  title={row.primary + " " + row.detail}
                  tabIndex={i === (v.selected[0] ?? 0) ? 0 : -1}
                  aria-current={position?.index === i ? "step" : undefined}
                  onClick={(e) => {
                    select(i, e.shiftKey, e.ctrlKey || e.metaKey);
                    if (!e.shiftKey && !e.ctrlKey && !e.metaKey) position?.select(i);
                  }}
                  onDoubleClick={review.properties}
                >
                  {position && <StepMark position={position} index={i} />}
                  <span className={css.num}>{String(i + 1).padStart(2, "0")}</span>
                  <span className={css.verb}>
                    <Icon />
                    {title(row.verb)}
                  </span>
                  <span className={css.summary}>
                    <span>{row.primary}</span>
                    {row.detail && <code>{row.detail}</code>}
                  </span>
                  {row.node.hasIn(["tap", "at"]) && (
                    <small title="Custom tap position">
                      <Crosshair aria-label="Custom tap position" />
                    </small>
                  )}
                  {row.timeout && (
                    <small>
                      <Clock3 />
                      {row.timeout}
                    </small>
                  )}
                </button>
                {issue && (
                  <Button
                    variant="quiet"
                    data-severity={issue.severity}
                    title={issue.message}
                    aria-label={issue.message}
                    onClick={() => review.go(issue)}
                  >
                    {issue.severity === "error" ? "⊗" : "⚠"}
                  </Button>
                )}
                {row.verb === "include" && (
                  <Button
                    variant="quiet"
                    aria-expanded={expanded === i}
                    aria-label={"Preview flow " + flowName(row)}
                    onClick={() => {
                      select(i);
                      expand(expanded === i ? undefined : row);
                    }}
                  >
                    {expanded === i ? "⌄" : "›"}
                  </Button>
                )}
                <IconButton
                  label={"Edit step " + (i + 1)}
                  className={css.more}
                  onClick={() => {
                    select(i);
                    review.properties();
                  }}
                >
                  <Pencil />
                </IconButton>
                <Menu
                  trigger={
                    <button
                      className={css.more}
                      aria-label={"Step " + (i + 1) + " actions"}
                      onPointerDown={choose}
                      onKeyDown={choose}
                    >
                      <Ellipsis />
                    </button>
                  }
                >
                  <MenuItem onSelect={() => edit(i)}>Edit intent</MenuItem>
                  <MenuItem onSelect={() => steps.reveal(i)}>Show source</MenuItem>
                  <MenuItem
                    onSelect={() => {
                      point(i);
                      add(i);
                    }}
                  >
                    Insert before
                  </MenuItem>
                  <MenuItem
                    onSelect={() => {
                      point(i + 1);
                      add(i + 1);
                    }}
                  >
                    Insert after
                  </MenuItem>
                  {recording?.r && <MenuItem onSelect={() => recording.start(i + 1)}>Record after</MenuItem>}
                  <MenuItem onSelect={() => point(i + 1)}>Set insertion point after</MenuItem>
                  <MenuItem
                    onSelect={() =>
                      void navigator.clipboard
                        .writeText(clipboard(model, v.selected))
                        .catch(() => steps.fail("Copy failed. Use the keyboard shortcut."))
                    }
                  >
                    Copy
                  </MenuItem>
                  <MenuItem onSelect={duplicate}>Duplicate</MenuItem>
                  <MenuItem
                    disabled={v.selected[0] === 0}
                    onSelect={() => run(() => steps.move(v.selected[0]! - 1))}
                  >
                    Move up
                  </MenuItem>
                  <MenuItem
                    disabled={v.selected.at(-1) === rows.length - 1}
                    onSelect={() => run(() => steps.move(v.selected.at(-1)! + 2))}
                  >
                    Move down
                  </MenuItem>
                  <MenuItem onSelect={remove}>Delete</MenuItem>
                </Menu>
              </div>
              {expanded === i && (
                <div className={css.expansion} onDragOver={(e) => e.stopPropagation()}>
                  <Preview name={flowName(row)} parents={[steps.doc.base.path]} />
                </div>
              )}
              {field && (
                <div className={css.inline}>
                  <span>{field.label}</span>
                  <Value
                    steps={steps}
                    index={i}
                    field={field}
                    close={() => {
                      edit(undefined);
                      restore();
                    }}
                  />
                </div>
              )}
            </div>
          );
        })}
        {end < rows.length && <div style={{ height: spacer(end, rows.length) }} />}
        {!rows.length && <p className={css.info}>No steps yet.</p>}
        <div className={css.add} data-drop={drop === rows.length}>
          <Button
            data-add
            variant="quiet"
            onClick={() => add(at)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
                e.preventDefault();
                steps.history(!e.shiftKey);
                restore();
              }
              if (e.key === "/") {
                e.preventDefault();
                add(at);
              }
            }}
          >
            <Plus />
            {at === rows.length ? "Add step" : at === 0 ? "Add at start" : "Add after step " + at}
          </Button>
        </div>
      </div>
      {adding != null && (
        <AddStep
          steps={steps}
          at={adding}
          close={() => {
            add(undefined);
            restore();
          }}
        />
      )}
    </>
  );
}
