import type { Schema } from "../api/client";

export type Item = Schema["Element"];
type Frame = Schema["Frame"];
type Size = { width: number; height: number };
export type Point = { x: number; y: number };
export type Selection = {
  snapshot: string;
  index?: number;
  point?: Point;
  resolution?: Schema["Resolution"] | "pending" | "failed";
};

export function pointSelection(snapshot: string, point: Point, resolution: Schema["Resolution"]): Selection {
  const index = resolution.status === "resolved" && resolution.candidates.length === 1
    ? resolution.candidates[0] : undefined;
  return { snapshot, point, resolution, index };
}

export function geometry(device: Schema["DeviceInfo"], pixels: [number, number]) {
  const { screen_width: width, screen_height: height } = device;
  if (!(width > 0 && height > 0)) return;
  // Refuse stale orientation data. Some devices round native dimensions by a pixel.
  if (Math.abs(pixels[0] / pixels[1] / (width / height) - 1) > 0.02) return;
  return { width, height };
}

export function pointAt(x: number, y: number, rect: Size & { left: number; top: number }, size: Size) {
  const u = (x - rect.left) / rect.width;
  const v = (y - rect.top) / rect.height;
  if (u >= 0 && u < 1 && v >= 0 && v < 1) return { x: u * size.width, y: v * size.height };
}

export function bounds(frame: Frame | null | undefined, size: Size) {
  if (!frame) return;
  const left = Math.max(0, frame.x), top = Math.max(0, frame.y);
  const width = Math.min(size.width, frame.x + frame.width) - left;
  const height = Math.min(size.height, frame.y + frame.height) - top;
  if (width > 0 && height > 0) return {
    left: left / size.width, top: top / size.height, width: width / size.width, height: height / size.height,
  };
}

export function indexElements(items: Item[]) {
  const byIndex = new Map(items.map(item => [item.index, item]));
  // Hover preview only. A locator ID does not tell us who receives a tap.
  function rank(item: Item) {
    const control = /^(tap|button|link|switch|toggle|input|textfield|text_field|checkbox|radio|slider)$/i.test(item.role);
    return control && !item.disabled ? 1 : 0;
  }
  const area = (item: Item) => item.frame!.width * item.frame!.height;
  const ordered = items.filter(item => item.frame && item.frame.width > 0 && item.frame.height > 0)
    .sort((a,b) => rank(b) - rank(a) || area(a) - area(b) || a.index - b.index);
  function hits(point: Point) {
    return ordered.filter(({ frame: f }) => f && point.x >= f.x && point.y >= f.y &&
      point.x < f.x + f.width && point.y < f.y + f.height);
  }
  function parents(item: Item) {
    const result: Item[] = [];
    const seen = new Set([item.index]);
    while (item.parent_index != null) {
      const parent = byIndex.get(item.parent_index);
      if (!parent || seen.has(parent.index)) break;
      seen.add(parent.index);
      result.unshift(parent);
      item = parent;
    }
    return result;
  }
  return { byIndex, hits, parents };
}

export function matches(item: Item, query: string) {
  const value = query.trim().toLowerCase();
  return !value || [item.id, item.text, item.role, item.type, item.selector]
    .some(field => field?.toLowerCase().includes(value));
}

export function name(item: Item) {
  return item.text || item.id || item.selector || item.type || "Element " + (item.index + 1);
}

export function zoomStep(scale: number, direction: number) {
  return Math.min(8, Math.max(0.05, scale * (direction > 0 ? 1.25 : 0.8)));
}

// Use the full frame, including any part clipped by the viewport.
export function relativePoint(frame: Frame | null | undefined, point?: Point): Point | undefined {
  if (!frame || !point || !Number.isFinite(frame.width) || !Number.isFinite(frame.height)
      || frame.width <= 0 || frame.height <= 0) return;
  return pointAt(point.x, point.y, { ...frame, left: frame.x, top: frame.y }, { width: 1, height: 1 });
}
