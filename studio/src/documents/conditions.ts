import type { Mapping } from "./structure";
export const kinds = ["visible", "hidden", "app", "min_elements", "audio", "layout", "all", "any"];
export const conditionKey = (c: Mapping) => kinds.find((k) => Object.hasOwn(c, k));
export function replaceCondition(original: Mapping, condition: Mapping) {
  return {
    ...Object.fromEntries(Object.entries(original).filter(([k]) => !kinds.includes(k))),
    ...condition,
  };
}
export function combine(original: Mapping, addition: Mapping) {
  const key = conditionKey(original);
  if (!key) return replaceCondition(original, addition);
  if ((key === "all" || key === "any") && Array.isArray(original[key]))
    return { ...original, [key]: [...original[key], addition] };
  return replaceCondition(original, { all: [{ [key]: original[key] }, addition] });
}
