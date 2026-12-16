import createClient from "openapi-fetch";
import { QueryClient } from "@tanstack/react-query";
import type { components, paths } from "./generated/schema";

export type Schema = components["schemas"];
export class StudioError extends Error {
  readonly detail: Schema["ErrorDetail"];
  constructor(detail: Schema["ErrorDetail"]) {
    super(detail.message);
    this.detail = detail;
  }
}

export function unwrap<T>(result: { data?: T; error?: Schema["ApiError"] }): T {
  if (result.error?.error) throw new StudioError(result.error.error);
  if (result.data === undefined) throw new Error("Studio returned an unexpected response.");
  return result.data;
}

export const queries = new QueryClient({
  defaultOptions: { queries: { retry: false, staleTime: 0 }, mutations: { retry: false } },
});

const baseUrl = "/api/v1";
const bootstrap = createClient<paths>({ baseUrl });
export const client = createClient<paths>({ baseUrl });
let credential: Promise<string> | undefined;

async function connect() {
  const response = await bootstrap.GET("/bootstrap", {
    params: { header: { "x-studio": "workbench" } },
    signal: AbortSignal.timeout(8000),
  });
  return unwrap(response).token;
}

client.use({
  async onRequest({ request }) {
    credential ??= connect().catch(error => {
      credential = undefined;
      throw error;
    });
    request.headers.set("Authorization", "Bearer " + await credential);
    return request;
  },
  onResponse({ response }) {
    // After a server restart, require a fresh credential on the next request.
    // Never automatically replay a write.
    if (response.status === 401) credential = undefined;
  },
});
