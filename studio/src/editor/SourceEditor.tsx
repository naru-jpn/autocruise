import { RecordingContext, RecordingOutline } from "../recording/Recording";
import { Review } from "../app/Problems";
import { atFile, nodeAt, rank, type Site } from "../documents/diagnostics";
import { useContext } from "react";
import { Library } from "./Library";
import { conditionKey } from "../documents/conditions";
import { map } from "../documents/structure";
import { useLayoutEffect, useRef, useState } from "react";
import { EditorView } from "@codemirror/view";
import { setDiagnostics } from "@codemirror/lint";
import { isolateHistory, redo, redoDepth, undo, undoDepth } from "@codemirror/commands";
import { openSearchPanel } from "@codemirror/search";
import { AlertCircle, Redo2, Search, Undo2 } from "lucide-react";
import type { Schema } from "../api/client";
import type { useDocuments } from "../api/documents";
import { location } from "../documents/session";
import { Button, IconButton } from "../components/ui/Controls";
import { StepsEditor } from "./StepsEditor";
import type { Steps } from "./useSteps";
import css from "./SourceEditor.module.css";

export type Jump = { diagnostic: Schema["Diagnostic"]; version: number; path: string };
type Workspace = ReturnType<typeof useDocuments>;

export function SourceEditor({
  workspace,
  jump,
  steps,
}: {
  workspace: Workspace;
  jump?: Jump;
  steps?: Steps;
}) {
  const recording = useContext(RecordingContext)?.r;
  const lib = useContext(Library);
  const review = useContext(Review);
  const outline = steps && !steps.v.source && steps.model;
  const viewState = steps?.v;
  const { session, store, disk, save, validate, resolveConflict } = workspace;
  const parent = useRef<HTMLDivElement>(null);
  const editor = useRef<EditorView>(null);
  const [compared, compare] = useState<string>();
  const [cursor, move] = useState("");
  const analysis = session?.analysis;
  const diagnostics = analysis?.diagnostics;
  const conflict = session?.conflict;
  const comparing = !!conflict && compared === conflict.revision;

  useLayoutEffect(() => {
    if (!session || !parent.current) return;
    const position = () => {
      const head = session.state.selection.main.head;
      const line = session.state.doc.lineAt(head);
      move("Ln " + line.number + ", Col " + (Array.from(line.text.slice(0, head - line.from)).length + 1));
    };
    const view = new EditorView({
      parent: parent.current,
      state: session.state,
      dispatchTransactions(transactions, view) {
        for (const tr of transactions) session.apply(tr);
        view.update(transactions);
        if (transactions.some((tr) => tr.selection || tr.docChanged)) position();
        if (transactions.some((tr) => tr.docChanged || tr.isUserEvent("undo") || tr.isUserEvent("redo")))
          store.changed();
        else if (
          viewState?.source &&
          viewState.version === session.version &&
          transactions.some((tr) => tr.selection)
        ) {
          viewState.followCursor();
          store.changed();
        }
      },
    });
    session.dispatch = view.dispatch;
    editor.current = view;
    position();
    view.scrollDOM.scrollTop = session.scroll.top;
    view.scrollDOM.scrollLeft = session.scroll.left;
    return () => {
      session.scroll = { top: view.scrollDOM.scrollTop, left: view.scrollDOM.scrollLeft };
      session.dispatch = undefined;
      editor.current = null;
      view.destroy();
    };
  }, [session, store, viewState]);

  useLayoutEffect(() => {
    if (!outline && editor.current) {
      const view = editor.current;
      view.requestMeasure();
      if (viewState?.selected.length)
        view.dispatch({ effects: EditorView.scrollIntoView(view.state.selection.main.head) });
    }
  }, [!!outline]);

  useLayoutEffect(() => {
    const view = editor.current;
    if (!view) return;
    if (!session) return;
    view.dispatch(
      setDiagnostics(
        view.state,
        (diagnostics ?? []).flatMap((d) => {
          const site = atFile(d, session.base.path);
          return site && d.severity !== "info"
            ? [{ ...range(session, site), severity: d.severity, message: d.message }]
            : [];
        }),
      ),
    );
  }, [session, diagnostics]);

  function range(doc: NonNullable<Workspace["session"]>, site: Site) {
    const node = nodeAt(doc, site);
    if (node?.range) return { from: node.range[0], to: node.range[1] };
    return location(doc.state, site.line ?? 1, site.column ?? 1);
  }
  useLayoutEffect(() => {
    const view = editor.current;
    if (!view || !session || !jump || jump.path !== session.base.path || jump.version !== session.version)
      return;
    if (outline) steps.mode(true);
    const { from, to } = range(session, jump.diagnostic);
    view.dispatch({
      selection: { anchor: from, head: to },
      effects: EditorView.scrollIntoView(from, { y: "center" }),
    });
    view.focus();
  }, [jump, session]);

  if (!session) return <p className={css.message}>{disk.error ? "Could not open the file." : "Opening…"}</p>;
  function submit() {
    // The next keystroke must not join a change that was already submitted.
    editor.current?.dispatch({ annotations: isolateHistory.of("full") });
    if (!recording?.busy && !recording?.restore) void save();
  }
  const issues = [...(diagnostics ?? [])].sort(rank);
  const first = issues[0];
  function cycle(back: boolean) {
    const list = issues.filter((d) => d.severity !== "info");
    if (!session || !list.length) return;
    const head = session.state.selection.main.from;
    const sorted = list
      .map((d) => ({ d, pos: range(session, atFile(d, session.base.path) ?? d).from }))
      .sort((a, b) => a.pos - b.pos);
    if (back) sorted.reverse();
    review.go((sorted.find((x) => (back ? x.pos < head : x.pos > head)) ?? sorted[0]!).d, true);
  }
  const dependencies = [...workspace.dirtyPaths].some(
    (path) =>
      path !== session.base.path &&
      ["config", "handler", "flow"].includes(store.sessions.get(path)!.base.kind),
  );
  const error = disk.error ? "Could not read the file. Your draft is still here." : session.error;
  return (
    <div
      className={css.root}
      onKeyDown={(event) => {
        if (recording?.locked && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "z") {
          event.preventDefault();
          if (!session.recording && !recording.busy) steps?.history(!event.shiftKey);
          return;
        }
        if (event.key === "F8") {
          event.preventDefault();
          cycle(event.shiftKey);
          return;
        }
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
          event.preventDefault();
          submit();
        }
      }}
    >
      <div className={css.toolbar}>
        <strong title={session.base.path}>{session.base.path}</strong>
        {session.dirty && <span aria-label="Unsaved changes">●</span>}
        {!session.base.revision && lib && (
          <Button
            variant="quiet"
            disabled={session.saving || session.recording || recording?.busy || recording?.loading}
            onClick={async () => {
              if (!confirm("Discard this unsaved draft?")) return;
              if (recording && !(await recording.discard())) return;
              store.sessions.delete(session.base.path);
              lib.open(lib.entries.find((f) => f.path !== session.base.path)?.path ?? "");
              store.changed();
            }}
          >
            Discard
          </Button>
        )}
        <Button disabled={session.checking || session.saving} onClick={() => validate()}>
          {session.checking ? "Checking…" : "Validate"}
        </Button>
        <Button
          variant="primary"
          disabled={
            recording?.loading ||
            !!recording?.restore ||
            recording?.locked ||
            !session.dirty ||
            !!conflict ||
            disk.isError ||
            session.saving
          }
          onClick={submit}
        >
          {session.saving ? "Saving…" : "Save"}
        </Button>
      </div>
      {session.rejected === session.version && !conflict && !disk.isError && (
        <div role="alert" className={css.message}>
          This file has errors. You can save your work and resolve them before running.
          <Button onClick={review.show}>Review problems</Button>
          <Button
            disabled={!!recording?.restore || recording?.locked || session.saving}
            onClick={() => void save(true)}
          >
            Save anyway
          </Button>
        </div>
      )}
      {error && session.rejected !== session.version && (
        <div role="alert" className={css.message}>
          {error}
          {disk.error && (
            <>
              <Button onClick={() => void disk.refetch()}>Retry</Button>
              <Button
                onClick={() => {
                  const link = document.createElement("a");
                  link.href = URL.createObjectURL(new Blob([session.source], { type: "text/plain" }));
                  link.download = session.base.path.split("/").pop()!;
                  link.click();
                  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
                }}
              >
                Download draft
              </Button>
            </>
          )}
        </div>
      )}
      {dependencies && session.base.kind === "scenario" && (
        <div className={css.message}>
          Validation and execution use saved flows, handlers and project settings.
        </div>
      )}
      {conflict && !disk.isError && (
        <div role="alert" className={css.message}>
          The file changed on disk. Your draft is still here.
          <Button onClick={() => compare(comparing ? undefined : conflict.revision)}>
            {comparing ? "Hide disk version" : "Compare changes"}
          </Button>
          <Button
            onClick={() => {
              if (confirm("Discard this draft and reload the disk version?")) resolveConflict(false);
            }}
          >
            Reload from disk
          </Button>
          {comparing && <Button onClick={() => resolveConflict(true)}>Keep draft for next save</Button>}
        </div>
      )}
      <div className={css.actions}>
        {steps ? (
          <>
            <button className={css.tab} aria-pressed={!!outline} onClick={() => steps.mode(false)}>
              Steps
            </button>
            <button className={css.tab} aria-pressed={!outline} onClick={() => steps.mode(true)}>
              Source
            </button>
          </>
        ) : (
          <strong>Source</strong>
        )}
        <span className={css.format}>
          {outline
            ? outline.rows.length +
              session.pending.length +
              (outline.rows.length + session.pending.length === 1 ? " step" : " steps")
            : session.base.format.toUpperCase()}
        </span>
        <IconButton
          label="Undo"
          disabled={session.recording || recording?.busy || !undoDepth(session.state)}
          onClick={() => {
            if (editor.current) undo(editor.current);
          }}
        >
          <Undo2 />
        </IconButton>
        <IconButton
          label="Redo"
          disabled={session.recording || recording?.busy || !redoDepth(session.state)}
          onClick={() => {
            if (editor.current) redo(editor.current);
          }}
        >
          <Redo2 />
        </IconButton>
        {!outline && !recording?.locked && (
          <IconButton
            label="Find in document"
            onClick={() => {
              if (editor.current) openSearchPanel(editor.current);
            }}
          >
            <Search />
          </IconButton>
        )}
      </div>
      {steps?.v.error && (
        <div className={css.message} role="alert">
          {steps.v.error}
          <Button onClick={() => steps.fail("")}>Dismiss</Button>
        </div>
      )}
      {steps && !outline && steps.v.reason && (
        <div className={css.message}>Steps unavailable. {steps.v.reason}</div>
      )}
      <div className={css.split}>
        {outline && (
          <div className={css.outline}>
            <h1>
              <button
                title="Document properties"
                onClick={() => {
                  steps.v.selected = [];
                  steps.changed();
                  review.properties();
                }}
              >
                {outline.name || session.base.path}
              </button>
            </h1>
            {session.base.kind === "handler" && (
              <button
                className={css.trigger}
                onClick={() => {
                  steps.v.selected = [];
                  steps.changed();
                  review.properties();
                }}
              >
                When · {conditionKey(map(outline.root.get("when", true)?.toJSON())) || "Set trigger"}　→　
                {outline.root.has("fail") ? "Fail" : "Handle"}
              </button>
            )}
            {outline.root.has("fail") ? (
              <p className={css.message}>Fail · {String(outline.root.get("fail"))}</p>
            ) : recording?.locked ? (
              <RecordingOutline r={recording} steps={steps} />
            ) : (
              <StepsEditor steps={steps} />
            )}
          </div>
        )}
        {!outline && recording?.locked && (
          <div className={css.disk}>
            Read only · {session.pending.length} unresolved actions omitted
            <pre>{session.source}</pre>
          </div>
        )}
        <div ref={parent} className={css.source} hidden={!!outline || recording?.locked} />
        {comparing && (
          <div className={css.disk}>
            <h2>On disk</h2>
            <pre>{conflict.source}</pre>
          </div>
        )}
      </div>
      <div className={css.status}>
        {recording?.locked ? (
          <span>Recording draft · {session.pending.length} unresolved</span>
        ) : first ? (
          <button data-severity={first.severity} title={first.message} onClick={review.show}>
            <AlertCircle />
            {first.path === session.base.path && first.line ? "Line " + first.line + " · " : null}
            {first.message}
          </button>
        ) : (
          <span role="status">
            {analysis ? "Validation passed" : session.checking ? "Checking…" : "Not validated"}
          </span>
        )}
        <span>
          {outline ? (steps.v.selected.length ? steps.v.selected.length + " selected" : "") : cursor}
        </span>
      </div>
    </div>
  );
}
