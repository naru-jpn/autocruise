import type { Schema } from "./client";

// Studio emits one JSON data line per frame. Decode UTF-8 across chunk boundaries.
export async function* events(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true });
      let end: number;
      while ((end = buffer.indexOf("\n\n")) !== -1) {
        const lines = buffer.slice(0, end).split("\n");
        buffer = buffer.slice(end + 2);
        const data = lines.find(line => line.startsWith("data: "));
        // Both reset and ordinary events contain the complete current state.
        if (data) yield JSON.parse(data.slice(6)) as Schema["SessionEvent"];
      }
    }
  } finally {
    await reader.cancel();
  }
}
