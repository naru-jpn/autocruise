import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { client, unwrap, type Schema } from "../api/client";
import { Row, Button } from "../components/ui/Controls";
import { ReviewImage } from "./StepReview";
import css from "./App.module.css";

export type Origin = { runId: string; path: string; revision: string; index: number };
export function useRecordedRun(run: Schema["RunSummary"] | undefined, open: (target: Origin) => void) {
  const [pick, select] = useState<{ id: string; index: number; before: boolean }>();
  const id = run?.id;
  const { data, isError } = useQuery({
    queryKey: ["recorded", id, run?.mtime],
    enabled: !!id,
    gcTime: 0,
    queryFn: async ({ signal }) =>
      unwrap(await client.GET("/runs/review", { params: { query: { run: id! } }, signal })),
  });
  if (!run || !id) return {};
  const rows = data?.steps ?? [];
  const i = pick?.id === id ? pick.index : rows.length - 1;
  const step = rows[i];
  const following = rows[i + 1];
  const canCompare = !!(step?.image && !step.error && following?.image);
  const before = !canCompare || !!(pick?.id === id && pick.before);
  const image = before ? step?.image : following?.image;
  const source = step?.source_step;
  const editor = (
    <div className={css.runRows}>
      <div className={css.pad}>
        <h1>{run.goal}</h1>
        <p>
          {run.status} · {run.steps} steps
        </p>
        {data?.path && data.source_hash && source != null && (
          <Button
            onClick={() =>
              open({ runId: id, path: data.path!, revision: data.source_hash!, index: source - 1 })
            }
          >
            Open in Workspace
          </Button>
        )}
      </div>
      {isError ? (
        <p className={css.pad}>Trace unavailable.</p>
      ) : (
        rows.map((row, index) => (
          <Row key={index} selected={i === index} onClick={() => select({ id, index, before: false })}>
            <span>{String(row.number).padStart(2, "0")}</span>
            <strong>
              {row.action === "done" ? "Check" : row.action === "escalate" ? "Failure" : row.action}
            </strong>
            <span>{row.error || (row.source_step != null ? "Step " + row.source_step : row.goal)}</span>
          </Row>
        ))
      )}
    </div>
  );
  const inspector = (
    <section className={css.reviewPanel} aria-label="Recorded observation">
      <div className={css.reviewTools}>
        <strong>Recorded{step ? " · " + step.number : ""}</strong>
        {canCompare && (
          <div className={css.toggle}>
            {["Before", "After"].map((label, n) => (
              <Button
                key={label}
                variant="quiet"
                aria-pressed={before === (n === 0)}
                onClick={() => select({ id, index: i, before: n === 0 })}
              >
                {label}
              </Button>
            ))}
          </div>
        )}
      </div>
      <div className={css.reviewTools}>{step?.error ?? step?.action}</div>
      {image ? (
        <ReviewImage
          key={id + ":" + image + ":" + i}
          id={id}
          file={image}
          side={before ? "recorded" : "following observation"}
          index={i}
        />
      ) : (
        <div className={css.empty}>{data || isError ? "No recorded image." : "Loading…"}</div>
      )}
      <div className={css.caption}>
        {canCompare && !before
          ? "First following trace image"
          : step?.error
            ? "Failure observation"
            : "Recorded observation"}
      </div>
    </section>
  );
  return { editor, inspector };
}
