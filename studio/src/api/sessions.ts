import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { client, queries, unwrap, type Schema } from "./client";
import { events } from "./events";

type Snapshot = Schema["SessionSnapshot"];
type Command = "pause" | "resume" | "step" | "stop";
const active = (s?: Snapshot) => !!s && !["stopped", "completed", "error"].includes(s.latest.state);
const key = ["execution"];

function update(next: Snapshot) {
  queries.setQueryData<Snapshot | null>(key, old =>
    old?.latest.session_id === next.latest.session_id && old.latest.seq >= next.latest.seq ? old : next);
}

export function useExecution(enabled: boolean) {
  const session = useQuery({
    queryKey: key, enabled, refetchOnWindowFocus: false, refetchOnReconnect: false,
    queryFn: async ({ signal }) => {
      const list = unwrap(await client.GET("/sessions", { signal }));
      return list.find(active) ?? list[0] ?? null;
    },
  });
  const [offline, setOffline] = useState(false);
  const action = useMutation({
    mutationFn: async (body: Schema["StartSession"] | Command) =>
      typeof body === "string"
        ? unwrap(await client.POST("/sessions/{session_id}/{command}", {
          params: { path: { session_id: session.data!.latest.session_id, command: body } },
        }))
        : unwrap(await client.POST("/sessions", { body })),
    onSuccess: update,
    onError: () => { void session.refetch(); },
  });
  const snapshot = session.data;
  const id = active(snapshot ?? undefined) ? snapshot?.latest.session_id : undefined;

  useEffect(() => {
    setOffline(false);
    if (!id || !snapshot) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer: ReturnType<typeof setTimeout>;
    let after = snapshot.latest.seq;
    async function listen(base: Snapshot, session_id: string) {
      try {
        const response = await client.GET("/sessions/{session_id}/events", {
          params: { path: { session_id }, query: { after } }, signal, parseAs: "stream",
        });
        if (signal.aborted) return;
        if (response.response.status === 404) {
          void session.refetch();
          return;
        }
        if (!response.data) throw new Error("Stream unavailable");
        setOffline(false);
        for await (const latest of events(response.data)) {
          if (signal.aborted) return;
          if (latest.session_id !== session_id || latest.seq <= after) continue;
          after = latest.seq;
          const next = { ...base, latest };
          update(next);
          if (!active(next)) return;
        }
      } catch {
        if (signal.aborted) return;
      }
      if (!signal.aborted) {
        setOffline(true);
        timer = setTimeout(() => void listen(base, session_id), 1000);
      }
    }
    void listen(snapshot, id);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id]);

  useEffect(() => {
    if (snapshot?.latest.state === "completed" && !snapshot.latest.debug)
      void queries.invalidateQueries({ queryKey: ["runs"] });
  }, [snapshot?.latest.session_id, snapshot?.latest.state]);

  return { snapshot, active: !!id, offline, action, session };
}
