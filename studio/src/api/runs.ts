import { useInfiniteQuery } from "@tanstack/react-query";
import { client, unwrap } from "./client";

export function useRuns(enabled: boolean) {
  return useInfiniteQuery({
    queryKey: ["runs"], enabled, initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => unwrap(await client.GET("/runs", {
      signal, params: { query: { offset: pageParam } },
    })),
    getNextPageParam: page => page.next_offset,
  });
}
