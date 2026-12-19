import { useRecordedRun, type Origin } from "./RecordedRun";
import { StepReview, useStepReview } from "./StepReview";
import { RecordingContext, RecordingProperties, useRecording } from "../recording/Recording";
import { Fields, Problems, Review } from "./Problems";
import { atFile, known, stepOf, rank, type Issue } from "../documents/diagnostics";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Library, NewDefinition } from "../editor/Library";
import { DocumentProperties } from "../editor/DocumentProperties";
import { FolderOpen, History, RefreshCw } from "lucide-react";
import { useSteps } from "../editor/useSteps";
import { StepProperties } from "../editor/StepFields";
import { SourceEditor, type Jump } from "../editor/SourceEditor";
import { client, unwrap } from "../api/client";
import { extensions } from "../editor/extensions";
import { useDocuments } from "../api/documents";
import { useProject, useProjectTree } from "../api/project";
import { useRuns } from "../api/runs";
import { Workbench } from "../components/layout/Workbench";
import { Button, IconButton, Row, Tabs } from "../components/ui/Controls";
import { useInspector, deviceLabel } from "../api/inspector";
import { InspectorSteps } from "./Locators";
import { DeviceMenu } from "./DeviceMenu";
import { Inspector } from "./Inspector";
import { Execution } from "./Execution";
import { useExecution } from "../api/sessions";
import { Tree } from "./Tree";
import css from "./App.module.css";

export function App() {
  const [runs, navigate] = useState(false);
  const [file, setFile] = useState("");
  const [runId, setRunId] = useState("");
  const [jump, setJump] = useState<Jump>();
  const focusRequest = useRef(0);
  const currentPath = useRef("");
  const [tab, setTab] = useState("overview");
  const [panel, reveal] = useState<{ pane: "editor" | "details" | "inspector" }>();
  const [pending, request] = useState<{ issue: Issue; source: boolean }>();
  const project = useProject();
  const execution = useExecution(project.isSuccess);
  const inspector = useInspector(execution, runs, project.data?.demo);
  const tree = useProjectTree(project.isSuccess && !runs);
  const history = useRuns(project.isSuccess && runs);
  const records = history.data?.pages.flatMap((p) => p.items) ?? [];
  const run = records.find((r) => r.id === runId) ?? records[0];
  const emptyProject = tree.isSuccess && !tree.data.some((entry) => entry.kind === "scenario");
  const path = file || (emptyProject ? "" : tree.data?.[0]?.path) || "";
  useEffect(() => {
    setJump((old) => (old?.path === path ? old : undefined));
  }, [path, runs]);
  currentPath.current = path;
  const workspace = useDocuments(runs ? "" : path);
  const { session, disk, dirtyPaths } = workspace;
  // New scenarios have no file in the project tree until their first Save.
  useEffect(() => {
    if (!tree.data) return;
    let cancelled = false;
    void client
      .GET("/recordings/unsaved")
      .then((result) => {
        if (cancelled) return;
        for (const path of unwrap(result)) {
          if (tree.data?.some((d) => d.path === path) || workspace.store.sessions.has(path)) continue;
          const blank = {
            path,
            revision: "",
            source: "name: Recovered\nsteps: []\n",
            format: "yaml",
            kind: "scenario",
            name: null,
            step_count: null,
            diagnostics: [],
          } as const;
          const doc = { ...blank, diagnostics: [] };
          workspace.store.receive(doc, extensions(doc));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [tree.data, workspace.store]);
  const steps = useSteps(workspace);
  const recording = useRecording(steps, inspector, () => reveal({ pane: "inspector" }), openProperties);
  const rec = recording.r;
  // An outstanding action can finish after Stop. Open it once, without
  // overriding Later or reopening a panel the user has just collapsed.
  const firstPending = rec?.doc.pending[0];
  useLayoutEffect(() => {
    if (!rec || rec.grant || !firstPending) return;
    recording.show(rec.selected ?? firstPending);
  }, [rec, rec?.grant, firstPending?.key]);
  const properties = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const panel = properties.current?.closest("section");
    if (panel) panel.scrollTop = 0;
  }, [path, steps?.index, steps?.v.source]);
  const draft = session?.draft;
  const analysis = session?.analysis;
  const diagnostics = analysis?.diagnostics ?? [];
  const groups = known(workspace.store);
  const problems = diagnostics.filter((d) => d.severity !== "info");
  const selected = problems
    .filter((d) => {
      const loc = atFile(d, path);
      return loc && stepOf(loc) === steps?.index;
    })
    .sort(rank);
  function openProperties() {
    setTab("overview");
    reveal({ pane: "details" });
  }
  function show() {
    setTab("diagnostics");
    reveal({ pane: "details" });
  }
  function go(issue: Issue, source = false) {
    focusRequest.current++;
    setFile(issue.path || path);
    request({ issue, source });
  }
  useLayoutEffect(() => {
    if (!pending || !session || session.base.path !== pending.issue.path) return;
    const d = pending.issue;
    const version = session.version;
    const index = stepOf(d);
    request(undefined);
    if (
      pending.source ||
      !steps?.model ||
      steps.v.source ||
      !d.field?.length ||
      d.code === "schema.extra_forbidden" ||
      d.code === "step.verb" ||
      (index != null && !steps.rows[index])
    ) {
      setJump({ path, version: session.version, diagnostic: d });
      reveal({ pane: "editor" });
      return;
    }
    if (index != null) steps.select(index);
    else {
      steps.v.selected = [];
      steps.changed();
    }
    setTab("overview");
    reveal({ pane: "details" });
    const token = focusRequest.current;
    let attempts = 0;
    function focus() {
      if (
        token !== focusRequest.current ||
        currentPath.current !== path ||
        workspace.store.sessions.get(path) !== session ||
        session?.version !== version
      )
        return;
      const root = properties.current;
      const key = String(d.field?.at(-1) ?? "").toLowerCase();
      const exact = Array.from(root?.querySelectorAll<HTMLElement>("[data-field]") ?? []).find(
        (el) => el.dataset.field === JSON.stringify(d.field),
      );
      const label = Array.from(root?.querySelectorAll("label") ?? []).find(
        (el) => el.textContent?.trim().toLowerCase().replace(/ \*$/, "") === key,
      );
      const target = (exact ?? label)?.querySelector<HTMLElement>("input,select");
      if (!target && attempts++ < 25 && d.argument) {
        setTimeout(focus, 40);
        return;
      }
      if (!target) {
        if (d.field?.length && (d.field[0] !== "steps" || d.field.length > 2)) {
          setJump({ path, version, diagnostic: d });
          reveal({ pane: "editor" });
        }
        return;
      }
      for (let node = target.parentElement; node; node = node.parentElement)
        if (node instanceof HTMLDetailsElement) node.open = true;
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "nearest" });
    }
    requestAnimationFrame(focus);
  }, [pending, session]);
  const entries = [...(tree.data ?? [])];
  for (const name of dirtyPaths) {
    if (!entries.some((entry) => entry.path === name)) {
      entries.push({ path: name, kind: workspace.store.sessions.get(name)!.base.kind });
    }
  }
  const current = runs ? run?.id : path;
  const resource = project.isError ? project : runs ? history : tree;
  const refresh = () => {
    void resource.refetch();
    if (!runs && path) void disk.refetch();
  };
  const message = resource.isError
    ? "Could not load Studio data"
    : !resource.data
      ? "Loading…"
      : runs
        ? "No runs recorded"
        : "No project documents";

  const { position, preview, openSource, showDevice } = useStepReview(
    execution,
    runs || rec?.grant || recording.control.wanted ? "" : path,
    session?.base.revision,
    draft?.source,
    steps,
    () => reveal({ pane: "inspector" }),
  );
  const [origin, setOrigin] = useState<Origin>();
  const recorded = useRecordedRun(runs ? run : undefined, (target) => {
    setOrigin(target);
    setFile(target.path);
    navigate(false);
  });
  useEffect(() => {
    if (!origin) return;
    if (runs || origin.path !== path) {
      setOrigin(undefined);
      return;
    }
    if (!session || session.base.path !== path) return;
    if (session.base.revision !== origin.revision || draft) return;
    if (steps?.v.source) {
      steps.mode(false);
      return;
    }
    if (!steps?.rows[origin.index]) return;
    steps.select(origin.index);
    openSource?.(origin.index, origin.runId);
    setOrigin(undefined);
  }, [origin, session, path, runs, steps?.v.source, steps?.model, draft?.source]);
  const selectedDevice = inspector.device ?? inspector.screen?.device;
  const device = selectedDevice ? deviceLabel(selectedDevice) : execution.active ? "Execution" : "No device";
  return (
    <RecordingContext.Provider value={recording}>
      <Review.Provider value={{ go, show, properties: openProperties, inspect: () => reveal({ pane: "inspector" }) }}>
        <Library.Provider value={{ project: project.data, entries, store: workspace.store, open: setFile }}>
          <StepReview.Provider value={position}>
            <Workbench
              revealPanel={panel}
              reading={Boolean(steps?.v.source || execution.active || rec?.grant)}
              detailsBar={
                <>
                  <Button variant="quiet" onClick={openProperties}>{runs ? "Result" : "Properties"}</Button>
                  <Button variant="quiet" onClick={show}>
                    {runs ? "Stop reason" : "Problems (" + problems.length + ")"}
                  </Button>
                  {!runs && !steps?.v.source && !rec?.locked && steps?.index != null && (
                    <span>Selected · Step {steps.index + 1}</span>
                  )}
                </>
              }
              revealEditor={jump}
              project={project.data?.name ?? "Local project"}
              device={runs || execution.active || project.data?.demo || !project.data ? device :
                <DeviceMenu state={inspector} reveal={() => { showDevice?.(); reveal({ pane: "inspector" }); }} />}
              runs={runs}
              onNavigate={navigate}
              status={
                <>
                  <span>{project.isError ? "API unavailable" : (project.data?.name ?? "Connecting…")}</span>
                  {execution.active
                    ? execution.snapshot?.latest.state
                    : dirtyPaths.size
                      ? dirtyPaths.size + " unsaved"
                      : runs
                        ? "Read only"
                        : project.data?.profile}
                </>
              }
              navigator={
                <>
                  <h2 className={css.strip}>
                    {runs ? <History /> : <FolderOpen />}
                    {runs ? "History" : "Project"}
                    {!runs && <NewDefinition />}
                    <IconButton label="Refresh" onClick={refresh}>
                      <RefreshCw />
                    </IconButton>
                  </h2>
                  <div className={css.files}>
                    {runs ? (
                      records.map((item) => (
                        <Row key={item.id} selected={item.id === current} onClick={() => setRunId(item.id)}>
                          <History />
                          <span>
                            {item.goal}
                            <small>{item.id}</small>
                          </span>
                          {item.status}
                        </Row>
                      ))
                    ) : (
                      <Tree
                        issues={groups}
                        dirty={dirtyPaths}
                        files={entries}
                        current={path}
                        select={setFile}
                      />
                    )}
                    {!current && <p className={css.pad}>{message}</p>}
                    {runs && history.hasNextPage && (
                      <Button
                        disabled={history.isFetchingNextPage}
                        onClick={() => void history.fetchNextPage()}
                      >
                        Load more
                      </Button>
                    )}
                  </div>
                </>
              }
              editor={
                <div className={css.document}>
                  {/* History can select any attempt, including one from the CLI. */}
                  {(runs
                    ? execution.active
                    : execution.snapshot || execution.session.error || session?.base.kind === "scenario") && (
                    <Execution
                      reviewingSave={!!session && session.rejected === session.version}
                      invalid={problems.some((d) => d.severity === "error")}
                      execution={execution}
                      matchesSource={!!position}
                      refreshing={inspector.refreshing}
                      serial={inspector.device?.serial}
                      doc={session?.base}
                      draft={draft}
                      blocked={
                        !!rec?.locked ||
                        !!rec?.restore ||
                        !!session?.conflict ||
                        disk.isError ||
                        !!session?.saving ||
                        !execution.session.isSuccess
                      }
                    />
                  )}
                  {origin &&
                    !runs &&
                    path === origin.path &&
                    session &&
                    (session.base.revision !== origin.revision || draft) && (
                      <div role="status" className={css.notice}>
                        This file differs from the recorded version.
                        <Button variant="quiet" onClick={() => setOrigin(undefined)}>
                          Dismiss
                        </Button>
                      </div>
                    )}
                  {project.data?.demo &&
                    !runs &&
                    !execution.active &&
                    !rec?.grant &&
                    !draft &&
                    path.startsWith("scenarios/0") && (
                      <p className={css.hint}>
                        Run this sample, or choose <strong>+</strong> in Project and record your own taps on
                        the bookshelf.
                      </p>
                    )}
                  {current ? (
                    runs ? (
                      recorded.editor
                    ) : (
                      <SourceEditor steps={steps} key={path} workspace={workspace} jump={jump} />
                    )
                  ) : (
                    <div className={css.empty} role="status">
                      <FolderOpen />
                      {!runs && emptyProject ? (
                        <>
                          <h1>No scenarios yet</h1>
                          <NewDefinition labeled />
                          <p>Try Library without a device in a separate terminal.</p>
                          <code>autocruise demo --port 7301</code>
                        </>
                      ) : (
                        <h1>{message}</h1>
                      )}
                      {project.isError && <p>Check that the Studio API is running on the configured port.</p>}
                      {(runs || !emptyProject) && (
                        <Button onClick={refresh}>{resource.isError ? "Retry" : "Refresh"}</Button>
                      )}
                    </div>
                  )}
                </div>
              }
              details={
                <Tabs
                  key={String(runs)}
                  label="Details"
                  value={tab}
                  onValueChange={setTab}
                  items={[
                    {
                      value: "overview",
                      label: runs ? "Result" : "Properties",
                      content: rec?.locked ? (
                        <RecordingProperties key={rec.focus} r={rec} />
                      ) : steps && steps.model && !steps.v.source ? (
                        <div ref={properties}>
                          <Fields.Provider value={selected}>
                            {selected
                              .filter(
                                (d) =>
                                  d.path !== path ||
                                  !d.field?.length ||
                                  d.field.length === 2 ||
                                  d.code === "schema.extra_forbidden",
                              )
                              .map((d, i) => (
                                <button
                                  key={i}
                                  data-severity={d.severity}
                                  className={css.problem}
                                  onClick={show}
                                >
                                  {d.message}
                                </button>
                              ))}
                            {steps.v.selected.length ? (
                              <StepProperties steps={steps} />
                            ) : (
                              <DocumentProperties key={path} steps={steps} />
                            )}
                          </Fields.Provider>
                        </div>
                      ) : (
                        <p className={css.pad}>
                          {runs
                            ? run?.status
                            : session &&
                              [
                                analysis?.name,
                                session.base.kind,
                                session.base.format,
                                analysis?.step_count != null
                                  ? analysis.step_count + (analysis.step_count === 1 ? " step" : " steps")
                                  : "",
                              ]
                                .filter(Boolean)
                                .join(" · ")}
                        </p>
                      ),
                    },
                    {
                      value: "diagnostics",
                      label: runs ? "Stop reason" : "Problems (" + problems.length + ")",
                      content: runs ? (
                        <p className={css.pad}>{run?.stop_reason}</p>
                      ) : (
                        <Problems
                          workspace={workspace}
                          groups={groups}
                          steps={steps}
                          paths={entries.map((f) => f.path)}
                        />
                      ),
                    },
                  ]}
                />
              }
              inspector={
                runs ? (
                  (recorded.inspector ?? <div className={css.empty}>No recording loaded</div>)
                ) : (
                  <InspectorSteps.Provider
                    value={
                      execution.active || rec?.busy
                        ? undefined
                        : rec?.grant && steps
                          ? { ...steps, insert: (items) => rec.manual(items) }
                          : rec?.locked
                            ? undefined
                            : steps
                    }
                  >
                    {preview}
                    <div style={{ display: preview ? "none" : "contents" }}>
                      <Inspector state={inspector} control={recording.control} />
                    </div>
                  </InspectorSteps.Provider>
                )
              }
            />
          </StepReview.Provider>
        </Library.Provider>
      </Review.Provider>
    </RecordingContext.Provider>
  );
}
