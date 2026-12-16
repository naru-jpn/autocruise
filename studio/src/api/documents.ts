import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";
import { useQuery } from "@tanstack/react-query";
import { client, queries, StudioError, unwrap, type Schema } from "./client";
import { DocumentStore, type DocumentSession } from "../documents/session";
import { extensions } from "../editor/extensions";

export type Draft = Schema["Draft"] & { revision: string };

function message(error: unknown) {
  return error instanceof StudioError ? error.message : "Could not reach Studio. Try again.";
}

export function useDocuments(path: string) {
  const [store] = useState(() => new DocumentStore());
  useSyncExternalStore(store.subscribe, store.snapshot, store.snapshot);
  const disk = useQuery({
    queryKey: ["document", path],
    enabled: Boolean(path) && store.sessions.get(path)?.base.revision !== "",
    queryFn: async ({ signal }) =>
      unwrap(
        await client.GET("/documents/{path}", {
          signal,
          params: { path: { path } },
        }),
      ),
  });
  useLayoutEffect(() => {
    if (disk.data && store.sessions.get(path)?.base.revision !== "")
      store.receive(disk.data, extensions(disk.data));
  }, [disk.data, store, path]);

  const session = store.sessions.get(path);
  const dirtyPaths = store.dirtyPaths;
  const dirty = dirtyPaths.size > 0;
  useEffect(() => {
    if (!dirty) return;
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const version = session?.version;
  useEffect(() => {
    if (!session || session.analysis || session.saving) return;
    const timer = setTimeout(() => {
      if (!session.analysis && !session.checking) void validate(session);
    }, 400);
    return () => clearTimeout(timer);
  }, [session, version, session?.saving, session?.analysis]);

  async function validate(target: DocumentSession) {
    const version = target.version;
    target.validation?.abort();
    const controller = (target.validation = new AbortController());
    const token = ++target.request;
    target.checking = true;
    target.error = undefined;
    store.changed();
    try {
      const result = unwrap(
        await client.POST("/documents/validate", {
          signal: controller.signal,
          body: { path: target.base.path, source: target.source },
        }),
      );
      if (target.version === version && target.request === token) {
        target.analysis = result;
        target.rejected = undefined;
      }
    } catch (error) {
      if (target.version === version && target.request === token) target.error = message(error);
    } finally {
      if (target.request === token) target.checking = false;
      store.changed();
    }
  }

  async function scanProject(paths: string[]) {
    store.scan?.abort();
    const controller = (store.scan = new AbortController());
    const signal = controller.signal;
    let cursor = 0,
      done = 0,
      failed = 0;
    async function worker() {
      while (cursor < paths.length && !signal.aborted) {
        const file = paths[cursor++]!;
        const target = store.sessions.get(file);
        const request = target?.request;
        try {
          const result = target
            ? unwrap(
                await client.POST("/documents/validate", {
                  signal,
                  body: { path: file, source: target.source },
                }),
              )
            : unwrap(await client.GET("/analysis/{path}", { signal, params: { path: { path: file } } }));
          if (signal.aborted) return;
          if (target === store.sessions.get(file) && request === target?.request) {
            if (target && !target.saving && !target.checking) target.analysis = result;
            else if (!target) store.reports.set(file, result);
          }
        } catch {
          if (signal.aborted) return;
          failed++;
        }
        store.progress = ++done + " / " + paths.length;
        store.changed();
      }
    }
    store.reports.clear();
    store.progress = "Checking project…";
    store.changed();
    await Promise.all([worker(), worker()]);
    if (!signal.aborted) {
      store.progress = failed ? failed + " files could not be checked." : "Checked " + done + " files";
      store.scan = undefined;
      store.changed();
    }
  }
  async function save(allowInvalid = false) {
    const target = session;
    const draft = target?.draft;
    if (!target || target.recording || target.pending.length || !draft || target.saving || target.conflict || disk.isError) return;
    if (allowInvalid && (target.rejected !== target.version || target.base.kind === "config")) return;
    target.validation?.abort();
    target.rejected = undefined;
    const queryKey = ["document", draft.path];
    const submitted = target.version;
    target.request++;
    target.checking = false;
    target.saving = true;
    target.error = undefined;
    store.changed();
    try {
      const doc = !draft.revision
        ? unwrap(
            await client.POST("/documents/create", {
              body: { path: draft.path, source: draft.source, allow_invalid: allowInvalid },
            }),
          )
        : unwrap(
            await client.PUT("/documents/{path}", {
              params: { path: { path: draft.path }, header: { "if-match": '"' + draft.revision + '"' } },
              body: { source: draft.source, allow_invalid: allowInvalid },
            }),
          );
      await queries.cancelQueries({ queryKey });
      target.saved(doc);
      queries.setQueryData(queryKey, doc);
      if (!draft.revision) void queries.invalidateQueries({ queryKey: ["tree"] });
      store.invalidate(doc.path, doc.kind === "config");
      if (["flow", "handler", "config"].includes(doc.kind)) {
        for (const other of store.sessions.values())
          if (other.outdated) void queries.invalidateQueries({ queryKey: ["document", other.base.path] });
      }
      if (doc.kind === "config") {
        void queries.invalidateQueries({ queryKey: ["project"] });
        void queries.invalidateQueries({ queryKey: ["tree"] });
      }
    } catch (error) {
      if (submitted === target.version) {
        target.error = message(error);
        if (error instanceof StudioError && error.detail.diagnostics?.length) {
          if (error.detail.code === "document_invalid" && target.base.kind !== "config")
            target.rejected = submitted;
          target.analysis = { name: null, step_count: null, diagnostics: error.detail.diagnostics };
        }
      }
      void queries.invalidateQueries({ queryKey });
    } finally {
      target.saving = false;
      store.changed();
    }
  }

  function resolveConflict(keep: boolean) {
    const doc = session?.conflict;
    if (!session || !doc || session.saving) return;
    if (keep) {
      session.saved(doc);
      store.changed();
    } else store.receive(doc, extensions(doc), true);
  }

  return {
    session,
    store,
    disk,
    dirtyPaths,
    save,
    scanProject,
    resolveConflict,
    validate: () => session && void validate(session),
  };
}
