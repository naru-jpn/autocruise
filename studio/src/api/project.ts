import { useQuery } from "@tanstack/react-query";
import { client, unwrap } from "./client";

export function useProject() {
  return useQuery({
    queryKey: ["project"],
    queryFn: async ({ signal }) => unwrap(await client.GET("/project", { signal })),
  });
}

export function useProjectTree(enabled: boolean) {
  return useQuery({
    queryKey: ["tree"], enabled,
    queryFn: async ({ signal }) => unwrap(await client.GET("/project/tree", { signal })),
  });
}
