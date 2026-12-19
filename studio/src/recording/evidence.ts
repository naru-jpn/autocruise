import { same, closeForReview, iosReviewMatch, iosStatusRows } from "./pixels";
import { client, unwrap, type Schema } from "../api/client";
import { indexElements, relativePoint, type Point } from "../app/hitTest";
import { pickedTarget } from "../app/locatorView";
import type { useInspector } from "../api/inspector";
import type { Issue } from "../documents/session";

type Inspector = ReturnType<typeof useInspector>;
type Sample = {
  snapshot: Schema["Screen"];
  frame: Schema["Display"];
  pixels: Uint8ClampedArray;
  time: number;
  reviewOnly: boolean;
  statusExcluded: boolean;
};
export type Option = { label: string; target: Record<string, unknown>; at?: Point };
export type Suggestion = { reason: Issue["reason"]; choices: Option[]; automatic?: Record<string, unknown> };

function sample(image: CanvasImageSource, smooth = false) {
  const thumb = document.createElement("canvas");
  // Average subpixels explicitly for review. Some browsers use point
  // sampling even with high imageSmoothingQuality at large scale ratios.
  const scale = smooth ? 4 : 1;
  thumb.width = 64 * scale;
  thumb.height = 112 * scale;
  const ctx = thumb.getContext("2d", { willReadFrequently: true })!;
  if (smooth) ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, 0, 0, thumb.width, thumb.height);
  const data = ctx.getImageData(0, 0, thumb.width, thumb.height).data;
  if (!smooth) return data;
  const result = new Uint8ClampedArray(64 * 112 * 4);
  for (let y = 0; y < 112; y++) {
    for (let x = 0; x < 64; x++) {
      for (let c = 0; c < 3; c++) {
        let sum = 0;
        for (let dy = 0; dy < scale; dy++) {
          const offset = ((y * scale + dy) * thumb.width + x * scale) * 4 + c;
          for (let dx = 0; dx < scale; dx++) sum += data[offset + dx * 4]!;
        }
        result[(y * 64 + x) * 4 + c] = sum / (scale * scale);
      }
    }
  }
  return result;
}

export function thumbnail(canvas: HTMLCanvasElement) {
  const copy = document.createElement("canvas");
  const scale = Math.min(1, 480 / Math.max(canvas.width, canvas.height));
  copy.width = Math.round(canvas.width * scale);
  copy.height = Math.round(canvas.height * scale);
  copy.getContext("2d")!.drawImage(canvas, 0, 0, copy.width, copy.height);
  return copy.toDataURL("image/jpeg", 0.8);
}

// A single read after settling. Never queue reads behind a gesture. A generation
// change also invalidates an observation whose HTTP response is still in flight.
export class Buffer {
  private sample?: Sample;
  private generation = 0;
  private busy = false;
  private last?: Uint8ClampedArray;
  private stable = 0;
  private next = 0;
  clear() {
    this.sample = undefined;
    this.generation++;
    this.last = undefined;
    this.next = performance.now() + 240;
  }
  async tick(state: Inspector) {
    const canvas = state.canvas.current,
      frame = state.latest.current?.frame;
    const grant = state.controlGrant,
      serial = state.device?.serial;
    if (!canvas || !frame || !grant || !serial || document.hidden) return;
    const now = performance.now(),
      pixels = sample(canvas);
    if (!this.last || !same(this.last, pixels)) {
      this.clear();
      this.last = pixels;
      this.stable = now;
      return;
    }
    if (this.busy || now < this.next || now - this.stable < 240) return;
    this.next = now + 1800;
    this.busy = true;
    const id = this.generation;
    try {
      const snapshot = unwrap(
        await client.POST("/observations", {
          body: { grant, serial, detailed: true, resolution: "logical" },
          signal: AbortSignal.timeout(4000),
        }),
      );
      const image = new Image();
      image.src = "data:" + snapshot.media_type + ";base64," + snapshot.image;
      await image.decode();
      const d = snapshot.device;
      if (
        id !== this.generation ||
        d.serial !== serial ||
        performance.now() - now > 1250 ||
        Math.abs(frame.width / frame.height / (d.screen_width / d.screen_height) - 1) > 0.02 ||
        !same(pixels, sample(canvas))
      )
        return;
      const reviewOnly = !same(pixels, sample(image));
      let statusExcluded = false;
      if (reviewOnly) {
        const video = sample(canvas, true), still = sample(image, true);
        if (!closeForReview(video, still)) {
          if (d.platform !== "ios" || frame.width >= frame.height || !iosReviewMatch(video, still)) return;
          statusExcluded = true;
        }
      }
      this.sample = { reviewOnly, statusExcluded, snapshot: { ...snapshot, image: "" }, frame, pixels, time: now };
    } catch {
      this.sample = undefined;
    } finally {
      this.busy = false;
    }
  }
  take(canvas: HTMLCanvasElement, frame: Schema["Display"], y: number) {
    const cached = this.sample;
    this.clear();
    if (
      cached &&
      (!cached.statusExcluded || y >= iosStatusRows / 112) &&
      cached.frame.stream === frame.stream &&
      cached.frame.config === frame.config &&
      frame.packet >= cached.frame.packet &&
      performance.now() - cached.time < 2200 &&
      same(cached.pixels, sample(canvas))
    )
      return cached;
  }
}

export async function suggest(
  { snapshot: screen, reviewOnly }: Pick<Sample,"snapshot"|"reviewOnly">,
  grant: string,
  point: Point,
): Promise<Suggestion> {
  const signal = AbortSignal.timeout(1500);
  const match = unwrap(
    await client.POST("/targets", { body: { grant, snapshot: screen.id, point }, signal }),
  );
  if (match.status === "stale") return { reason: "stale", choices: [] };
  const elements = screen.elements;
  const hits = indexElements(elements)
    .hits(point)
    .filter((item) => !item.disabled);
  const selected = match.candidates[0];
  const ordered = hits.sort((a, b) => Number(b.index === selected) - Number(a.index === selected));
  const result: Suggestion = { reason: match.status === "resolved" ? "position" : match.status, choices: [] };
  for (const item of ordered.slice(0, 6)) {
    const candidates = unwrap(
      await client.POST("/locators", { body: { selected: item.index, elements }, signal }),
    );
    const best = candidates.find((c) => c.recommended) ?? candidates.find((c) => c.total === 1);
    if (!best || best.total !== 1 || !best.matches.includes(item.index)) continue;
    const target = pickedTarget(best),
      at = relativePoint(item.frame, point);
    result.choices.push({ label: item.role + " · " + best.yaml, target, at });
    if (
      !reviewOnly &&
      match.status === "resolved" &&
      match.candidates.length === 1 &&
      selected === item.index &&
      best.recommended &&
      best.target.id &&
      best.target.index == null &&
      best.target.id !== item.text &&
      !best.target.text &&
      at &&
      Math.abs(at.x - 0.5) < 0.25 &&
      Math.abs(at.y - 0.5) < 0.25
    ) {
      result.automatic = { tap: target };
      return result;
    }
  }
  return result;
}
