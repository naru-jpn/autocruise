import { Crosshair } from "lucide-react";
import { useState } from "react";
import type { Point } from "../app/hitTest";
import { Inline } from "../app/Problems";
import css from "./Steps.module.css";

type Props = {
  index?: number;
  value?: Point;
  picked?: Point;
  change: (point?: Point) => void;
};

const percent = (v: number) => {
  const n = v * 100;
  const short = Number(n.toPrecision(12));
  return short === 100 && v < 1 ? n : short;
};

function percentageLabel(v: number) {
  const n = percent(v);
  if (n > 99.99) return ">99.99%";
  if (n > 0 && n < 0.01) return "<0.01%";
  return Number(n.toFixed(2)) + "%";
}

export function TapPosition({ index, value, picked, change }: Props) {
  const path = ["steps", index ?? 0, "tap", "at"];
  const valid = value && [value.x, value.y].every(n => Number.isFinite(n) && n >= 0 && n < 1);
  return (
    <div className={css.position} data-field={JSON.stringify(path)}>
      <label>
        <span>Position</span>
        <select value={value ? "custom" : "default"}
          onChange={e => change(e.target.value === "default" ? undefined : { x: 0.5, y: 0.5 })}>
          <option value="default">Default</option>
          <option value="custom">Custom</option>
        </select>
      </label>
      {picked && <button type="button" onClick={() => change(picked)}>
        Use picked position ({percentageLabel(picked.x)}, {percentageLabel(picked.y)})
      </button>}
      {value && <div className={css.coordinates}>
        {valid && <div className={css.frame} aria-hidden="true">
          <Crosshair style={{ left: value.x * 100 + "%", top: value.y * 100 + "%" }} />
        </div>}
        {(["x", "y"] as const).map(axis =>
          <div key={axis} data-field={JSON.stringify([...path, axis])}>
            <Axis axis={axis} value={value[axis]} commit={n => change({ ...value, [axis]: n })} />
            {index != null && <Inline field={[...path, axis]} />}
          </div>
        )}
        <button type="button" onClick={() => change()}>Reset to default</button>
      </div>}
      {index != null && <Inline field={path} />}
    </div>
  );
}

function Axis({ axis, value, commit }: { axis: string; value: number; commit: (n: number) => void }) {
  const [edit, set] = useState<{ original: number; text: string }>();
  const draft = edit?.original === value ? edit.text : undefined;
  const display = Number.isFinite(value) ? String(percent(value)) : "";
  const invalid = draft !== undefined && (!draft.trim() || !(Number(draft) >= 0 && Number(draft) < 100));
  return <>
    <label>
      <span>{axis.toUpperCase()} (%)</span>
      <input type="number" step="any" required min="0" value={draft ?? display}
        onChange={e => {
          const n = e.target.valueAsNumber;
          e.target.setCustomValidity(n >= 0 && n < 100 ? "" : "Enter 0 or more and less than 100.");
          set({ original: value, text: e.target.value });
        }}
        onBlur={() => {
          if (invalid) return;
          if (draft !== undefined && draft !== display) commit(Number(draft) / 100);
          set(undefined);
        }}
        onKeyDown={e => {
          e.stopPropagation();
          if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); }
          if (e.key === "Escape") { e.currentTarget.setCustomValidity(""); set(undefined); }
        }} />
    </label>
    {invalid && <small role="alert">Enter 0 or more and less than 100. Position unchanged.</small>}
  </>;
}
