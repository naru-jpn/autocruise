import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const port = Number(process.env.STUDIO_API_PORT ?? 7300);
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("STUDIO_API_PORT must be an integer from 1 to 65535");
}

export default defineConfig({
  plugins: [react()],
  build: {
    license: { fileName: "THIRD_PARTY_LICENSES.md" },
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: "query", test: /node_modules[/\\]@tanstack[/\\]/ }, { name: "icons", test: /node_modules[/\\]lucide-react[/\\]/ }, { name: "yaml", test: /node_modules[/\\]yaml[/\\]/ }, { name: "codemirror", test: /node_modules[/\\](?:@codemirror|@lezer)[/\\]/ }],
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    cors: false,
    proxy: {
      // Retain the browser host so Studio can verify same-origin writes.
      "/api/": { target: `http://127.0.0.1:${port}`, changeOrigin: false },
    },
  },
});
