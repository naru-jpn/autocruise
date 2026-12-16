import type { Schema } from "../api/client";

type Point = Schema["Position"];
export type Gesture = Schema["Command"]["gesture"];
export type Area = { left: number; top: number; width: number; height: number };
type Pointer = { clientX: number; clientY: number };

export function fit(rect: Area, image: { width: number; height: number }): Area {
  const scale = Math.min(rect.width / image.width, rect.height / image.height);
  const width = image.width * scale, height = image.height * scale;
  return { width, height, left: rect.left + (rect.width - width) / 2, top: rect.top + (rect.height - height) / 2 };
}

export function position(event: Pointer, area: Area): Point | undefined {
  const x = (event.clientX - area.left) / area.width, y = (event.clientY - area.top) / area.height;
  if (x >= 0 && x < 1 && y >= 0 && y < 1) return { x, y };
}

export function press(area: Area, start: Point, time: number) {
  let moved = false;
  let canceled = false;
  const distance = (p: Point) => Math.hypot((p.x - start.x) * area.width, (p.y - start.y) * area.height);
  function move(point?: Point) {
    if (!point) canceled = true;
    else if (distance(point) >= 6) moved = true;
    return !canceled && moved;
  }
  function finish(end: Point | undefined, now: number): Gesture | undefined {
    move(end);
    const elapsed = now - time;
    if (canceled || !end || elapsed < 0 || elapsed > 1200) return;
    if (!moved) return elapsed <= 450 ? { kind: "tap", start } : undefined;
    if (distance(end) < 6) return;
    return { kind: "swipe", start, end, duration: Math.max(80, Math.round(elapsed)) };
  }
  return { move, finish };
}

// One short, bounded displacement. Never replay a backlog of individual DOM events.
export function wheelBuffer() {
  let pending: { start: Point; axis: "x" | "y"; delta: number; time: number } | undefined;
  return {
    push(start: Point, dx: number, dy: number, mode: number, area: Area, now: number) {
      if (!dx && !dy) return;
      const axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
      const length = axis === "x" ? area.width : area.height;
      const delta = (axis === "x" ? dx : dy) * (mode === 1 ? 16 : mode === 2 ? length : 1) / length;
      if (!pending || pending.axis !== axis || pending.delta * delta < 0 || now - pending.time > 180 ||
        Math.hypot(start.x - pending.start.x, start.y - pending.start.y) > 0.08) {
        pending = { start, axis, delta: 0, time: now };
      }
      pending.delta = Math.min(0.32, Math.max(-0.32, pending.delta + delta));
      pending.time = now;
    },
    take(now: number): Gesture | undefined {
      const item = pending;
      pending = undefined;
      if (!item || now - item.time > 300 || Math.abs(item.delta) < 0.012) return;
      const { start, axis, delta } = item;
      const end = { ...start };
      // Shorten a stroke near an edge, never move its anchor or reverse it.
      end[axis] = Math.max(0.01, Math.min(0.99, start[axis] - delta));
      const travel = (start[axis] - end[axis]) * Math.sign(delta);
      if (travel < 0.012) return;
      return { kind: "wheel", start, end, duration: Math.round(160 + 700 * travel) };
    },
    clear() { pending = undefined; },
  };
}
