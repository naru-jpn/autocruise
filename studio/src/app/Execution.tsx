import { failureLabel } from "./progress";
import { RecordButton, RecordingContext, RecordingNotice } from "../recording/Recording";
import { useContext } from "react";
import { Review } from "./Problems";
import { Pause, Play, Square, StepForward } from "lucide-react";
import { StudioError, type Schema } from "../api/client";
import type { Draft } from "../api/documents";
import type { useExecution } from "../api/sessions";
import { Button } from "../components/ui/Controls";
import css from "./App.module.css";

type Props = {
  execution: ReturnType<typeof useExecution>;
  doc?: Schema["Document"];
  draft?: Draft;
  matchesSource: boolean;
  refreshing?: boolean;
  blocked: boolean;
  invalid: boolean;
  reviewingSave: boolean;
  serial?: string;
};

export function Execution({
  execution,
  matchesSource,
  refreshing,
  doc,
  draft,
  blocked,
  invalid,
  reviewingSave,
  serial,
}: Props) {
  const { snapshot, active, offline, action, session } = execution;
  const recording = useContext(RecordingContext)?.r;
  const review = useContext(Review);
  const event = snapshot?.latest;
  const state = event?.state;
  const reason =
    event?.error === "device_unavailable"
      ? "Device unavailable. Check the connection and rein service."
      : event?.error === "platform_mismatch"
        ? "Choose a device matching the scenario platform."
        : event?.error?.replaceAll("_", " ");
  const outcome = event?.result || reason || state || "";
  const progress =
    event &&
    snapshot &&
    (state === "paused" || state === "stopped" || (event.result && event.failed_step == null)
      ? event.completed_steps + " of " + snapshot.step_count + " completed"
      : event.parent_index != null
        ? "Step " + (event.parent_index + 1) + " of " + snapshot.step_count
        : "");
  const busy = action.isPending || session.isFetching;
  const start = (mode: Schema["StartSession"]["mode"]) => {
    if (doc) action.mutate({ mode, serial, path: doc.path, revision: doc.revision, source: draft?.source });
  };
  const error = action.error || session.error;
  return (
    <>
      <div className={css.toolbar}>
        {!active && <RecordButton />}
        {event && (active || matchesSource) && !recording?.grant && (
          <span role="status" className={css.progress}>
            {snapshot?.path !== doc?.path && snapshot?.path + " · "}
            <strong data-result={event.result}>{outcome.charAt(0).toUpperCase() + outcome.slice(1)}</strong>
            {progress && " · " + progress}
            {event.failure_code && " · " + failureLabel(event.failure_code)}
            {event.debug && " · Debug"}
            {event.attempt > 1 && " · Attempt " + event.attempt}
            {active &&
              snapshot?.path === doc?.path &&
              !matchesSource &&
              " · Snapshot"}
            {event.intervened && " · Manual intervention"}
            {snapshot?.evidence_suppressed && " · Evidence off"}
            {offline && " · Reconnecting…"}
          </span>
        )}
        {active ? (
          <>
            {state === "paused" ? (
              <>
                <Button disabled={busy || refreshing} onClick={() => action.mutate("resume")}>
                  <Play />
                  Resume
                </Button>
                <Button disabled={busy || refreshing} onClick={() => action.mutate("step")}>
                  <StepForward />
                  {event?.debug ? "Step" : "Step in debug"}
                </Button>
              </>
            ) : (
              <Button
                disabled={busy || (state !== "running" && state !== "preparing")}
                onClick={() => action.mutate("pause")}
              >
                <Pause />
                Pause
              </Button>
            )}
            <Button disabled={busy || state === "stopping"} onClick={() => action.mutate("stop")}>
              <Square />
              Stop
            </Button>
          </>
        ) : (
          doc?.kind === "scenario" &&
          !recording?.grant && (
            <>
              <Button disabled={busy || invalid || blocked || !!draft} onClick={() => start("run")}>
                <Play />
                Run
              </Button>
              <Button disabled={busy || invalid || blocked} onClick={() => start("debug")}>
                {draft ? "Debug draft" : "Debug"}
              </Button>
              <Button disabled={busy || invalid || blocked} onClick={() => start("step")}>
                <StepForward />
                Step
              </Button>
            </>
          )
        )}
      </div>
      {!active && <RecordingNotice />}
      {!active && !recording?.locked && !reviewingSave && doc?.kind === "scenario" && (
        <>
          {invalid ? (
            <p className={css.notice}>
              Resolve errors before running.{" "}
              <Button variant="quiet" onClick={review.show}>
                Review problems
              </Button>
            </p>
          ) : blocked ? (
            <p className={css.notice}>Check the file and session status before starting.</p>
          ) : draft ? (
            <p className={css.hint}>Save to run, or debug this draft with saved dependencies.</p>
          ) : null}
        </>
      )}
      {error && (
        <p className={css.notice} role="alert">
          {error instanceof StudioError ? error.message : "Could not reach Studio."}
          <Button
            onClick={() => {
              action.reset();
              void session.refetch();
            }}
          >
            Refresh
          </Button>
        </p>
      )}
    </>
  );
}
