import type { Schema } from "../api/client";
type Event = Schema["SessionEvent"];

// At a pause the runner's parent_index points ahead, even before setup.
export function executionIndex(event: Event) {
  if (event.failed_step != null) return event.failed_step;
  if (["running", "stepping", "pausing"].includes(event.state) && event.parent_index != null)
    return event.parent_index;
  return event.completed_steps - 1;
}

export function stepStatus(event: Event, index: number) {
  if (event.failed_step === index) return "Failed";
  if (index < event.completed_steps) return event.recovered_steps.includes(index) ? "Recovered" : "Passed";
  return executionIndex(event) === index && ["running", "stepping", "pausing"].includes(event.state)
    ? "Running"
    : "Not run";
}

export function failureLabel(code?: string | null) {
  return code === "target_missing" ? "Element not found" : code?.replaceAll("_", " ");
}
