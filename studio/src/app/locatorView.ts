import type { Schema } from "../api/client";

type Candidate = Schema["Candidate"];

export function locatorView(candidates?: Candidate[], preview?: Candidate) {
  const recommended = candidates?.find(c => c.recommended);
  const primary = recommended ?? candidates?.find(c => c.target.index != null) ?? candidates?.[0];
  const matches = preview && candidates?.includes(preview) ? preview.matches : undefined;
  return { recommended, primary, matches };
}

export function count({ target, total }: Candidate) {
  if (target.index != null) return (target.index + 1) + " of " + total;
  return total === 1 ? "1 match" : total + " matches";
}

export function reason({ target, total, recommended }: Candidate, text?: string) {
  if (target.index != null) return "Depends on element order.";
  const note = target.text ? "Depends on displayed text." :
    target.selector ? "Uses the driver’s exact selector." :
    target.id ? "Uses the element ID." : "Matches by role alone.";
  if (total > 1) return "Too broad for Tap or Type. " + note;
  if (recommended && target.id && target.id === text && !target.text) return target.role ?
    "The role distinguishes this ID, which matches the displayed text." :
    "This ID is unique here and matches the displayed text.";
  if (recommended && target.id && !target.text) return target.role ?
    "The role distinguishes elements with the same ID." : "This ID is unique on this screen.";
  return note;
}

export type PickAction = "tap" | "expect" | "type";

export function actionsFor(candidate: Candidate, item: {index: number; disabled?: boolean}): PickAction[] {
  if (!candidate.matches.includes(item.index)) return [];
  return candidate.matches.length === 1 && !item.disabled ? ["tap", "expect", "type"] : ["expect"];
}

// The API includes null for unused fields. Keep all constraints, including index zero.
export function pickedTarget(candidate: Candidate) {
  return Object.fromEntries(Object.entries(candidate.target).filter(([, value]) => value != null));
}
