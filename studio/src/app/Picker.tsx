import { useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { Group, Panel, Separator } from "react-resizable-panels";
import { ChevronDown, ChevronRight, ImagePlus, Minus, Plus, Search } from "lucide-react";
import type { Preview, useInspector } from "../api/inspector";
import { Button, IconButton, Row, Tabs } from "../components/ui/Controls";
import { bounds, geometry, indexElements, matches, name, pointAt, zoomStep, type Item, type Point } from "./hitTest";
import { Locators, useLocators } from "./Locators";
import css from "./Picker.module.css";

type State = ReturnType<typeof useInspector>;
type Props = { state: State; screen: Preview };
type Choice = (item: Item, point?: Point) => void;

function Details({ item, selection, metadata, parents, candidates, choose, locators }: {
  selection: State["selection"];
  metadata?: NonNullable<Preview["metadata"]>[number];
  locators: ReturnType<typeof useLocators>;
  item?: Item; parents: Item[]; candidates: Item[]; choose: Choice;
}) {
  const result = selection?.resolution;
  const rowWarning = result && typeof result !== "string" && result.reasons.includes("shared_cell_bounds")
    ? "The button spans the row, but only its label may respond. Check the tap location before replay." : undefined;
  const options = candidates.length > (item ? 1 : 0) && <div className={css.candidates} role="group" aria-label="Elements at this point">
    {candidates.map(entry => <Button key={entry.index} aria-pressed={item?.index === entry.index}
      title={name(entry)} onClick={() => choose(entry)}>
      {entry.role || "Element"} #{entry.index + 1} · {name(entry)}
    </Button>)}
  </div>;
  if (!item) {
    const message = !result ? "Select an element on the screen or in the list to inspect it."
      : result === "pending" ? "Checking this point…"
      : result === "failed" ? "Could not check this point. Select an element from the list."
      : result.status === "stale" ? "Snapshot unavailable. Refresh the screen or use Elements."
      : result.status === "unmatched" ? "No tappable control here. Choose an element to inspect it."
      : rowWarning ? rowWarning
      : result.reasons.includes("possible_touch_interceptor") ? "Another view may intercept this tap. Choose an element to inspect."
      : "Overlapping controls. Choose an element to inspect.";
    return <div className={css.details}><p role="status" className={css.hint}>{message}</p>{options}</div>;
  }
  const frame = item.frame;
  const flags = ["disabled", "selected", "focused", "checked"] as const;
  const states = flags.filter(flag => item[flag]);
  return <div className={css.details}>
    {rowWarning && <p className={css.hint}>{rowWarning}</p>}
    {options}
    {!!parents.length && <div className={css.path} aria-label="Reported ancestors">
      {parents.map(parent => <span key={parent.index}>
        <button title={name(parent)} onClick={() => choose(parent)}>{parent.role || name(parent)}</button>
        <ChevronRight />
      </span>)}{item.role}
    </div>}
    <h2 title={name(item)}>{name(item)}</h2>
    <Locators state={locators} item={item} point={selection?.point} />
    <dl>
      <dt>Role</dt><dd>{item.role || "—"}</dd>
      <dt>ID</dt><dd><code>{item.id || "—"}</code></dd>
      <dt>Text</dt><dd>{item.text || "—"}</dd>
      <dt title="X, Y, width, height in device units">Frame</dt><dd>{frame ? [frame.x,frame.y,frame.width,frame.height].map(n => +n.toFixed(1))
        .join(", ") : "Unavailable"}</dd>
      {item.type && <><dt>Type</dt><dd>{item.type}</dd></>}
      {metadata?.window_layer != null && <><dt>Window layer</dt><dd>{metadata.window_layer}</dd></>}
      {metadata?.drawing_order != null && <><dt title="Relative to siblings under the same parent">Drawing order</dt><dd>{metadata.drawing_order}</dd></>}
      {!!states.length && <><dt>State</dt><dd>{states.join(", ")}</dd></>}
      {item.selector && <><dt>Selector</dt><dd><code>{item.selector}</code></dd></>}
    </dl>
  </div>;
}

function Elements({ screen, state, choose, preview }: Props & {
  choose: Choice; preview: (item?: Item) => void;
}) {
  const rows = useMemo(() => screen.elements.filter(item => matches(item, state.query)), [screen.elements, state.query]);
  const root = useRef<HTMLDivElement>(null);
  function move(event: KeyboardEvent, position: number) {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const index = Math.max(0, Math.min(rows.length - 1, position + (event.key === "ArrowDown" ? 1 : -1)));
    root.current?.querySelectorAll("button")[index]?.focus();
  }
  return <div className={css.elements}>
    <label><Search /><input type="search" value={state.query} aria-label="Search elements"
      placeholder="Search text, ID, role…" onChange={e => state.setQuery(e.target.value)}
      onKeyDown={e => {
        if (e.key === "Enter" && rows[0]) choose(rows[0]);
        else move(e, -1);
      }} /></label>
    <div ref={root} className={css.rows} onMouseLeave={() => preview()} onBlur={() => preview()}>
      {rows.map((item, i) => <Row key={item.index} selected={state.selection?.index === item.index}
        onMouseEnter={() => preview(item)} onFocus={() => preview(item)}
        onKeyDown={e => move(e, i)} onClick={() => choose(item)}>
        <span>{item.index + 1}</span><span title={name(item)}>{name(item)}</span><span>{item.role}</span>
      </Row>)}
      {!rows.length && <p className={css.hint}>{state.query ? "No matching elements." : "No elements reported."}</p>}
    </div>
  </div>;
}

export function Picker({ state, screen }: Props) {
  const { selection, zoom, setZoom, panel, setPanel } = state;
  const root = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [space, resize] = useState({ width: 1, height: 1 });
  const [hover, highlight] = useState<Item>();
  const [pointer, locate] = useState<Point>();
  const [miss, setMiss] = useState("");
  const [changed, setChanged] = useState(false);
  useLayoutEffect(() => {
    if (!miss) return;
    const timer = setTimeout(() => setMiss(""), 1600);
    return () => clearTimeout(timer);
  }, [miss]);
  const press = useRef<{ screen: Preview; point: Point; item?: Item; x: number; y: number } | null>(null);
  const src = useMemo(() => "data:" + screen.media_type + ";base64," + screen.image,
    [screen.image, screen.media_type]);
  const index = useMemo(() => indexElements(screen.elements), [screen.elements]);
  const selected = selection?.index != null ? index.byIndex.get(selection.index) : undefined;
  const locators = useLocators(selected, screen.elements);
  const preview = panel === "element" ? locators.matches : undefined;
  const logical = geometry(screen.device, screen.pixels);
  const ratio = screen.pixels[1] / screen.pixels[0];
  const baseWidth = logical?.width ?? screen.pixels[0];
  const fit = Math.min(space.width, space.height / ratio) / baseWidth;
  const scale = zoom ?? fit;
  const width = baseWidth * scale;
  const height = width * ratio;
  const open = panel !== "closed";
  const candidates = useMemo(() => {
    const result = selection?.resolution;
    if (!result || typeof result === "string") return [];
    return result.candidates.flatMap(id => index.byIndex.get(id) ?? []);
  }, [selection, index]);
  const hovered = hover && index.byIndex.get(hover.index) === hover ? hover :
    pointer && logical ? index.hits({ x: pointer.x * logical.width, y: pointer.y * logical.height })[0] : undefined;
  const active = hovered ?? selected;
  const box = logical && active && bounds(active.frame, logical);

  useLayoutEffect(() => {
    const node = viewport.current!;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) resize({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // Keep the selected control in view when zooming or opening the details panel.
  useLayoutEffect(() => {
    const node = viewport.current!;
    const target = selected && logical && bounds(selected.frame, logical);
    const x = target ? target.left + target.width / 2 : 0.5;
    const y = target ? target.top + target.height / 2 : 0.5;
    node.scrollLeft = x * width - node.clientWidth / 2;
    node.scrollTop = y * height - node.clientHeight / 2;
    locate(undefined);
  }, [width, height, space.width, space.height, selected]);

  useLayoutEffect(() => {
    root.current?.querySelector('[role="tabpanel"]')?.scrollTo(0, 0);
  }, [selected]);

  function choose(item: Item, point?: Point) {
    setMiss("");
    highlight(undefined);
    locate(undefined);
    state.pick(screen, { snapshot: screen.id, index: item.index, point, resolution: point ? selection?.resolution : undefined });
    root.current?.focus({ preventScroll: true });
  }

  function position(event: PointerEvent<HTMLDivElement>) {
    return pointAt(event.clientX, event.clientY, event.currentTarget.getBoundingClientRect(), { width: 1, height: 1 });
  }

  function keys(event: KeyboardEvent) {
    if (panel === "element" && locators.recommended && (event.metaKey || event.ctrlKey) &&
        !event.altKey && !event.shiftKey && event.key.toLowerCase() === "c" &&
        window.getSelection()?.isCollapsed && event.target instanceof HTMLElement &&
        !event.target.closest("input, textarea, [contenteditable]")) {
      event.preventDefault();
      void locators.copy(locators.recommended);
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey || event.target instanceof HTMLInputElement) return;
    if (event.key === "+" || event.key === "=") setZoom(zoomStep(scale, 1));
    else if (event.key === "-") setZoom(zoomStep(scale, -1));
    else if (event.key === "0") setZoom(null);
    else if (event.target === root.current && ["ArrowDown","ArrowUp"].includes(event.key)) {
      if (selection?.resolution && !selected && !candidates.length) return;
      const next = candidates.length > 1 || !selected ? candidates : screen.elements;
      const i = next.findIndex(item => item.index === selected?.index);
      const start = i < 0 && event.key === "ArrowUp" ? 0 : i;
      const item = next[(start + (event.key === "ArrowDown" ? 1 : -1) + next.length) % next.length];
      if (item) choose(item, candidates.length > 1 ? selection?.point : undefined);
    } else return;
    event.preventDefault();
  }

  // Anchor labels to the visible part of the image, including when panned.
  const scroll = viewport.current;
  const viewX = scroll?.scrollLeft ?? 0;
  const viewY = scroll?.scrollTop ?? 0;
  const labelX = box ? Math.max(viewX, Math.min(box.left * width, Math.min(width, viewX + space.width) - 184)) : 0;
  const labelTop = box && box.top * height - viewY > 30 ? box.top * height - 27 :
    box ? (box.top + box.height) * height + 3 : 0;
  const labelY = Math.max(viewY, Math.min(height - 25, viewY + space.height - 25, labelTop));

  const drawer = <div className={css.drawer}>
    <Tabs className={css.tabs} label="Inspection" value={panel} onValueChange={value => { locators.show(undefined); setPanel(value); }} items={[
      { value: "element", label: "Element", content: <Details key={selected?.index} item={selected} selection={selection} locators={locators}
        metadata={selected ? screen.metadata?.[selected.index] : undefined}
        parents={selected ? index.parents(selected) : []} candidates={candidates}
        choose={item => choose(item, selection?.point)} /> },
      { value: "elements", label: "Elements (" + screen.elements.length + ")",
        content: <Elements state={state} screen={screen} preview={highlight} choose={choose} /> },
    ]} />
    {open && <IconButton className={css.collapse} label="Collapse details" onClick={() => {
      highlight(undefined); locators.show(undefined); setPanel("closed");
    }}><ChevronDown /></IconButton>}
  </div>;

  return <div ref={root} className={css.picker} tabIndex={0} role="group" aria-label="Element picker"
    onKeyDown={keys}>
    <Group orientation="vertical">
      <Panel id="preview" minSize="130px">
        <div className={css.preview}>
          <div className={css.viewport} ref={viewport} onScroll={() => locate(undefined)}>
            <div className={css.stage} style={{ width, height }} onPointerLeave={() => locate(undefined)}
              onPointerMove={e => { if (e.pointerType !== "touch") locate(position(e)); }}
              onPointerDown={e => {
                press.current = null;
                if (!logical || e.button !== 0 || !e.isPrimary) return;
                const point = pointAt(e.clientX, e.clientY, e.currentTarget.getBoundingClientRect(), logical);
                if (point) press.current = { screen, point, item: index.hits(point)[0], x: e.clientX, y: e.clientY };
              }}
              onPointerCancel={() => { press.current = null; locate(undefined); }}
              onPointerUp={e => {
                const down = press.current;
                press.current = null;
                if (!down || !e.isPrimary || e.button !== 0 || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5) return;
                setChanged(down.screen.id !== screen.id);
                if (down.screen.id !== screen.id) {
                  setMiss(screen.id);
                  return;
                }
                if (down.item) {
                  setMiss("");
                  highlight(undefined);
                  locate(undefined);
                  void state.pickPoint(down.screen, down.point);
                  root.current?.focus({ preventScroll: true });
                }
                else setMiss(down.screen.id);
              }}>
              <img alt="Device screen" draggable={false} src={src} />
              {logical && preview?.map(id => {
                const rect = bounds(index.byIndex.get(id)?.frame, logical);
                return rect && <div key={id} aria-hidden className={css.highlight} style={{
                  left: rect.left*width, top: rect.top*height, width: rect.width*width, height: rect.height*height,
                }} />;
              })}
              {!preview && box && <div className={css.highlight} style={{ left: box.left*width, top: box.top*height,
                width: box.width*width, height: box.height*height }} />}
              {!preview && box && hovered && <span className={css.label} style={{
                left: labelX, top: labelY,
              }}>{hovered.role} · {name(hovered)}</span>}
            </div>
          </div>
          {(!logical || miss === screen.id || (active && !box)) && <span role="status" className={css.note}>
            {!logical ? "Screen dimensions unavailable. Use Elements." :
              active && !box ? "No visible frame" : changed ? "Screen changed. Pick again." : "No element at this point"}
          </span>}
          <div className={css.tools}>
            <Button variant="quiet" aria-pressed={zoom === null} onClick={() => setZoom(null)}>Fit</Button>
            <IconButton label="Zoom out (−)" disabled={scale <= 0.05} onClick={() => setZoom(zoomStep(scale,-1))}><Minus /></IconButton>
            <button className={css.percent} title="Actual size" onClick={() => setZoom(1)}>{Math.round(scale*100)}%</button>
            <IconButton label="Zoom in (+)" disabled={scale >= 8} onClick={() => setZoom(zoomStep(scale,1))}><Plus /></IconButton>
            {!state.session && <IconButton disabled={state.refreshing} label="Capture new full-resolution screen and freeze"
              onClick={() => state.refresh(true)}><ImagePlus /></IconButton>}
            <span title="Image dimensions">{screen.pixels.join(" × ")}</span>
          </div>
        </div>
      </Panel>
      {open && <Separator className={css.divider} aria-label="Resize element details" />}
      {open && <Panel id="element-details" minSize="156px" defaultSize="38%" maxSize="65%">{drawer}</Panel>}
    </Group>
    {!open && drawer}
  </div>;
}
