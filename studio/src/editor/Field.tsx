import { Inline } from "../app/Problems";
export function Field({
  field,
  label,
  value,
  save,
  hint,
  list,
}: {
  field?: (string | number)[];
  label: string;
  value: string;
  save: (v: string) => void;
  hint?: string;
  list?: string;
}) {
  return (
    <label data-field={field ? JSON.stringify(field) : undefined}>
      <span>{label}</span>
      <input
        key={value}
        defaultValue={value}
        placeholder={hint}
        list={list}
        autoComplete="off"
        onBlur={(e) => {
          if (e.target.value !== value) {
            const input = e.target.value;
            e.target.value = value;
            save(input);
          }
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape") e.currentTarget.value = value;
          if (["Escape", "Enter"].includes(e.key)) e.currentTarget.blur();
        }}
      />
      {field && <Inline field={field} />}
    </label>
  );
}
