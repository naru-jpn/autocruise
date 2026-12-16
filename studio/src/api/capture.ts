import type { Schema } from "./client";

type Screen = Schema["Screen"];

// Measure cadence from the start of each capture. Leave breathing room even
// when the device takes longer than one interval to answer.
export function nextDelay(unchanged: number, elapsed: number) {
  const interval = unchanged >= 5 ? 2000 : unchanged >= 2 ? 1000 : 500;
  return Math.max(75, interval - elapsed);
}

export function sameScreen(a: Screen | undefined, b: Screen) {
  return a?.image === b.image && JSON.stringify(a.elements) === JSON.stringify(b.elements);
}

// Keep the in-flight read alive across pane changes. Aborting browser fetch
// cannot cancel a device call that the server has already dispatched.
export function captureQueue() {
  let pending = Promise.resolve();
  return (read: () => Promise<void>) => {
    pending = pending.then(read, read);
    return pending;
  };
}
