import { executionIndex, stepStatus, failureLabel } from "./progress";
import { createContext, useEffect, useRef, useState } from "react";
import { Check, CircleAlert, LoaderCircle, X } from "lucide-react";
import type { Steps } from "../editor/useSteps";
import { client, unwrap, type Schema } from "../api/client";
import type { useExecution } from "../api/sessions";
import { Button } from "../components/ui/Controls";
import css from "./App.module.css";

type Position = { index: number; event: Schema["SessionEvent"]; select: (index: number) => void };
export const StepReview = createContext<Position | undefined>(undefined);

export function useStepReview(
  execution: ReturnType<typeof useExecution>,
  path: string,
  revision: string | undefined,
  source: string | undefined,
  steps: Steps | undefined,
  reveal: () => void,
) {
  const [digest, setDigest] = useState<{ source: string; hash: string }>();
  const [selected, setSelected] = useState<{ key: string; index: number }>();
  const { snapshot, action } = execution;
  const event = snapshot?.latest;
  useEffect(() => {
    if (source === undefined || !event || !crypto.subtle) return;
    let cancelled = false;
    void crypto.subtle.digest("SHA-256", new TextEncoder().encode(source)).then((bytes) => {
      if (!cancelled)
        setDigest({
          source,
          hash:
            "sha256:" + Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join(""),
        });
    });
    return () => {
      cancelled = true;
    };
  }, [source, event?.session_id]);
  const hash = source === undefined ? revision : digest?.source === source ? digest.hash : undefined;
  const paused = event?.state === "paused";
  const completed = event?.state === "completed";
  const match = !!snapshot && snapshot.path === path && snapshot.source_hash === hash;
  const current = event ? executionIndex(event) : -1;
  const key =
    match && event && !action.isPending && (paused || completed)
      ? [event.session_id, event.attempt, event.state, current].join("/")
      : undefined;
  const followed = useRef<string | undefined>(undefined);
  const [dismissed, dismiss] = useState("");
  const ready = !!steps?.model && !steps.v.source;
  useEffect(() => {
    if (execution.active) followed.current = event?.session_id;
    if (!key || !event || !ready || followed.current !== event.session_id) return;
    if (current < 0) {
      if (steps?.v.selected.length) {
        steps.v.selected = [];
        steps.changed();
      }
      return;
    }
    if (completed) followed.current = undefined;
    if (steps?.index !== current) steps?.select(current);
    if (completed || paused) reveal();
  }, [key, ready, execution.active, event?.session_id]);
  useEffect(() => {
    setSelected((old) => (old?.key === key ? old : undefined));
  }, [key]);
  if (!match || !event) return {};
  const position = {
    index: current,
    event,
    select(i: number) {
      if (!key) return;
      dismiss("");
      setSelected({ key, index: i });
      reveal();
    },
  };
  const manual = selected?.key === key ? selected?.index : undefined;
  const index = manual ?? current;
  const show =
    key &&
    index >= 0 &&
    dismissed !== key &&
    !snapshot.evidence_suppressed &&
    (manual != null || completed || (paused && event.kind === "observation.available"));
  const preview = show && (
    <StepImage
      key={key + "/" + index}
      event={event}
      index={index}
      unrun={index >= event.completed_steps && event.failed_step !== index}
      review={manual != null}
      close={() => {
        setSelected(undefined);
        if (manual == null || current < 0) dismiss(key);
        if (current >= 0) steps?.select(current);
        else if (steps) {
          steps.v.selected = [];
          steps.changed();
        }
      }}
    />
  );
  return {
    position,
    preview,
    showDevice: () => { setSelected(undefined); if (key) dismiss(key); },
    openSource: (i: number, runId: string) => {
      if (!key) return;
      if (runId === event.session_id + "/" + event.run_id) position.select(i);
      else {
        setSelected(undefined);
        dismiss(key);
      }
    },
  };
}

export function StepMark({ position, index }: { position: Position; index: number }) {
  const e = position.event;
  const status = stepStatus(e, index);
  const Icon =
    status === "Passed"
      ? Check
      : status === "Failed"
        ? X
        : status === "Recovered"
          ? CircleAlert
          : status === "Running"
            ? LoaderCircle
            : null;
  return (
    <span className={css.stepMark} data-state={status} role="img" aria-label={status} title={status}>
      {Icon && <Icon />}
    </span>
  );
}

function StepImage({
  event,
  index,
  unrun,
  review,
  close,
}: {
  event: Schema["SessionEvent"];
  index: number;
  unrun: boolean;
  review: boolean;
  close: () => void;
}) {
  const [info, setInfo] = useState<Schema["ReviewStep"] | null>();
  const [before, choose] = useState(false);
  const id = event.session_id;
  useEffect(() => {
    if (unrun) return;
    const controller = new AbortController();
    const signal = controller.signal;
    void client
      .GET("/sessions/{session_id}/steps/{index}", {
        params: { path: { session_id: id, index } },
        signal,
        cache: "no-store",
      })
      .then((result) => {
        if (!signal.aborted) setInfo(unwrap<Schema["ReviewStep"]>(result));
      })
      .catch(() => {
        if (!signal.aborted) setInfo(null);
      });
    return () => controller.abort();
  }, [id, index, unrun, event.observation]);
  const side =
    before && info?.before
      ? "before"
      : info?.last
        ? "last"
        : info?.after
          ? "after"
          : info?.before
            ? "before"
            : undefined;
  const failure = failureLabel(event.failure_code);
  const description = side === "last" ? "Last observation" : side === "before" ? "Before" : "After";
  return (
    <section className={css.reviewPanel} aria-label="Step review">
      <div className={css.reviewTools}>
        <strong>
          {review ? "Review · " : ""}Step {index + 1}
        </strong>
        {info?.before && (info.after || info.last) ? (
          <div className={css.toggle}>
            <Button variant="quiet" aria-pressed={side === "before"} onClick={() => choose(true)}>
              Before
            </Button>
            <Button variant="quiet" aria-pressed={side !== "before"} onClick={() => choose(false)}>
              {info.last ? "Last observation" : "After"}
            </Button>
          </div>
        ) : side ? (
          <span>{description}</span>
        ) : null}
      </div>
      <div className={css.reviewTools}>
        <span>
          {unrun ? "Not run" : event.failed_step === index ? failure || "Failed" : stepStatus(event, index)}
        </span>
        <Button variant="quiet" onClick={close}>
          {review ? "Return to current" : event.state === "paused" ? "Inspect current" : "Back to Inspector"}
        </Button>
      </div>
      {side ? (
        <ReviewImage
          key={side}
          id={id}
          index={index}
          side={side}
          attempt={event.attempt}
          marker={side === "before" ? info?.marker : null}
        />
      ) : (
        <div className={css.empty} role="status">
          {unrun
            ? "This step has not run yet."
            : info === undefined
              ? "Loading…"
              : "No image available for this step."}
        </div>
      )}
      <div className={css.caption}>
        {side === "before" && !info?.after && !info?.last
          ? "No observation after this step."
          : side === "last"
            ? "Last screen observed during this step."
            : side === "before" && info?.marker
              ? "Tap location"
              : ""}
      </div>
    </section>
  );
}

type ImageProps = {
  id: string;
  index: number;
  side: string;
  marker?: number[] | null;
  attempt?: number;
  file?: string;
};
export function ReviewImage({ id, index, side, marker, attempt, file }: ImageProps) {
  const [image, setImage] = useState<string | null>();
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let url: string | undefined;
    const request = file
      ? client.GET("/runs/image", {
          params: { query: { run: id, image: file } },
          parseAs: "blob",
          signal,
          cache: "no-store",
        })
      : client.GET("/sessions/{session_id}/steps/{index}/frame", {
          params: {
            path: { session_id: id, index },
            query: { side: side as "before" | "after" | "last", attempt },
          },
          parseAs: "blob",
          signal,
          cache: "no-store",
        });
    void request
      .then(({ data }) => {
        if (!signal.aborted) setImage(data ? (url = URL.createObjectURL(data)) : null);
      })
      .catch(() => {
        if (!signal.aborted) setImage(null);
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [id, index, side, attempt, file]);
  return image ? (
    <div className={css.reviewImage}>
      <img src={image} alt={"Step " + (index + 1) + " · " + side} onError={() => setImage(null)} />
      {marker && (
        <span className={css.tap} style={{ left: marker[0]! * 100 + "%", top: marker[1]! * 100 + "%" }} />
      )}
    </div>
  ) : (
    <div className={css.empty} role="status">
      {image === null ? "Image unavailable." : "Loading…"}
    </div>
  );
}
