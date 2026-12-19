import { client, unwrap, type Schema } from "../api/client";
import type { useInspector } from "../api/inspector";
import type { DocumentSession, Issue } from "../documents/session";
import type { Block } from "../documents/outline";
import type { Gesture } from "../app/gestures";
import { Buffer, suggest, thumbnail, type Option, type Suggestion } from "./evidence";
import { commit, insert } from "./document";

type Write = Schema["RecordingWrite"];
type Inspector = ReturnType<typeof useInspector>;
type Evidence = { image: string; left: number; top: number; choices: Option[] };
type Outcome = "unknown" | "sent" | "rejected";
export type Admission = { waitForDemo?: Promise<void>; recording: Write; finish: (result: Outcome) => void };
export type Prepare = (
  gesture: Gesture,
  frame: Schema["Display"],
  w: number,
  h: number,
) => Admission | undefined;

export class Recorder {
  doc: DocumentSession;
  changed: () => void;
  buffer = new Buffer();
  evidence = new Map<string, Evidence>();
  grant = "";
  at = 0;
  count = 0;
  focus = "";
  loading = true;
  busy = false;
  error = "";
  restore?: NonNullable<Write["draft"]>;
  private key: string | null = null;
  private tracking = false;
  private last = "";
  resumeVersion = -1;
  private writes = Promise.resolve();
  saving = 0;
  constructor(doc: DocumentSession, changed: () => void) {
    this.doc = doc;
    this.changed = changed;
  }
  get locked() {
    return this.doc.recording || this.busy || this.doc.pending.length > 0;
  }
  get selected() {
    return this.doc.pending.find((p) => p.key === this.focus);
  }
  async load() {
    try {
      const path = this.doc.base.path;
      const { draft } = unwrap(await client.GET("/recordings", { params: { query: { path } } }));
      if (draft) {
        this.key = draft.key;
        this.restore = draft;
      }
    } catch {
      this.error = "Could not check for recovered actions.";
    } finally {
      this.loading = false;
      this.changed();
    }
  }
  recover(accept: boolean) {
    const d = this.restore;
    if (!d) return;
    if (accept) {
      if (d.revision !== this.doc.base.revision || (this.doc.dirty && this.doc.base.revision)) return;
      this.doc.record([{ from: 0, to: this.doc.state.doc.length, insert: d.source }], d.pending);
      this.focus = d.pending[0]?.key ?? "";
    }
    this.restore = undefined;
    this.tracking = accept;
    if (!accept) this.write(null);
    this.changed();
  }
  async discard() {
    this.tracking = false;
    await this.writes;
    if (this.error) return false;
    if (this.key) {
      this.write(null);
      await this.writes;
    }
    return !this.error;
  }
  private checkpoint(pending = this.doc.pending): NonNullable<Write["draft"]> {
    const { path, revision } = this.doc.base;
    return { path, revision, source: this.doc.source, key: crypto.randomUUID(), pending, version: 1 };
  }
  private write(draft: Write["draft"]) {
    const path = this.doc.base.path;
    this.saving++;
    this.writes = this.writes.then(async () => {
      try {
        if (this.error) return;
        const result = await client.PUT("/recordings", {
          body: { path, previous: this.key, draft },
          signal: AbortSignal.timeout(5000),
        });
        if (!result.response.ok) throw Error();
        this.key = draft?.key ?? null;
      } catch {
        this.error =
          "Recovery copy could not be updated. Check storage or another tab before recording again.";
        this.stop();
      } finally {
        this.saving--;
        this.changed();
      }
    });
  }
  sync() {
    if (!this.tracking || this.busy || this.error) return;
    for (const key of this.evidence.keys()) {
      if (!this.doc.pending.some((row) => row.key === key)) this.evidence.delete(key);
    }
    const version = this.doc.version + ":" + this.doc.base.revision + ":" + this.doc.dirty;
    if (version === this.last) return;
    this.last = version;
    if (this.doc.dirty) this.write(this.checkpoint());
    else if (this.key || this.saving) this.write(null);
  }
  start(grant: string, at: number) {
    this.grant = grant;
    this.doc.recording = true;
    this.at = at;
    this.count = 0;
    this.tracking = true;
    this.sync();
    this.focus = "";
    this.buffer.clear();
    this.changed();
  }
  stop() {
    this.grant = "";
    this.resumeVersion = this.doc.version;
    this.doc.recording = false;
    this.buffer.clear();
    this.changed();
  }
  manual(items: Block[]) {
    if (!this.grant || this.busy) throw Error("Check the recording before adding this step.");
    commit(this.doc, this.at, items);
    this.at += items.length;
    this.count += items.length;
    this.sync();
    this.changed();
  }
  review(item: Issue, step?: Record<string, unknown>) {
    if (this.busy || !this.doc.pending.includes(item)) return;
    if (step) {
      insert(this.doc, item.at, step, item);
      if (item.at <= this.at) this.at++;
    } else
      this.doc.record(
        [],
        this.doc.pending.filter((p) => p.key !== item.key),
      );
    this.focus = this.doc.pending[0]?.key ?? "";
    this.evidence.delete(item.key);
    this.sync();
    this.changed();
  }
  prepare(
    state: Inspector,
    gesture: Gesture,
    frame: Schema["Display"],
    width: number,
    height: number,
  ): Admission {
    if (
      !this.grant ||
      state.controlGrant !== this.grant ||
      !state.canvas.current ||
      !width ||
      !height ||
      this.busy ||
      this.saving ||
      this.error ||
      this.doc.conflict
    )
      throw Error("Input not sent. Check the recording.");
    const { x, y } = gesture.start;
    // Python rounds exact ties to even. Match the actual driver coordinates.
    function pixel(value: number) {
      const lower = Math.floor(value);
      return value - lower === 0.5 && lower % 2 === 0 ? lower : Math.round(value);
    }
    // Shorten decimals only when the driver would receive the same pixels.
    function fraction(value: number, size: number) {
      const short = Number(value.toFixed(5));
      return short < 1 && pixel(short * size) === pixel(value * size) ? short : value;
    }
    const point = ({ x, y }: Gesture["start"]) => ({ x: fraction(x, width), y: fraction(y, height) });
    const swipe =
      gesture.kind === "tap"
        ? undefined
        : { from: point(gesture.start), to: point(gesture.end), duration: gesture.duration + "ms" };
    const item: Issue = {
      key: crypto.randomUUID(),
      at: this.at,
      reason: "unknown",
      x: pixel(x * width),
      y: pixel(y * height),
      swipe,
    };
    // Library delivers exact elements with the displayed image.
    const snapshot = state.demo ? state.latest.current?.snapshot : undefined;
    const cached = snapshot ? { snapshot, reviewOnly: false } : this.buffer.take(state.canvas.current, frame, y);
    const screen =
      cached?.snapshot.device.screen_width === width && cached.snapshot.device.screen_height === height
        ? cached
        : undefined;
    const image = thumbnail(state.canvas.current);
    const draft = this.checkpoint([...this.doc.pending, item]);
    const recording = { path: draft.path, previous: this.key, draft };
    const grant = this.grant;
    const evidence: Evidence = { image, left: x, top: y, choices: [] };
    this.busy = true;
    this.changed();
    // Resolve against a pinned snapshot in parallel with the only input POST.
    let suggestion: Suggestion | undefined;
    let resolving: Promise<void> | undefined;
    if (screen && !swipe)
      resolving = Promise.resolve()
        .then(() => suggest(screen, grant, { x: item.x, y: item.y }))
        .catch((): Suggestion => ({ reason: "stale", choices: [] }))
        .then((result) => {
          suggestion = result;
          // A late response can enrich the review, never rewrite a user's edits.
          if (this.evidence.get(item.key) === evidence) {
            evidence.choices = result.choices;
            this.changed();
          }
        });
    return {
      waitForDemo: snapshot ? resolving : undefined,
      recording,
      finish: (result) => {
        try {
          if (result === "rejected") {
            this.stop();
            return;
          }
          this.key = draft.key;
          const resolution = result === "sent" ? suggestion : undefined;
          const step = result === "sent" && swipe ? { swipe } : resolution?.automatic;
          if (result === "sent") item.reason = resolution?.reason ?? (screen ? "position" : "missing");
          if (step) {
            insert(this.doc, item.at, step);
            this.at++;
          } else {
            this.doc.record([], draft.pending);
            evidence.choices = resolution?.choices ?? [];
            if (this.evidence.size >= 24) this.evidence.delete(this.evidence.keys().next().value!);
            this.evidence.set(item.key, evidence);
          }
          this.count++;
          if (!this.grant) this.resumeVersion = this.doc.version;
          if (result === "unknown") this.stop();
        } catch {
          this.doc.record([], draft.pending);
          this.stop();
        } finally {
          this.busy = false;
          this.last = "";
          this.sync();
          this.changed();
        }
      },
    };
  }
}
