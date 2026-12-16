import { QueryClientProvider } from "@tanstack/react-query";
import { queries } from "./api/client";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { TooltipProvider } from "./components/ui/Controls";
import "./styles/base.css";

const root = document.getElementById("root");
if (!root) throw new Error("Missing Studio root element");

const query = new URLSearchParams(location.search);
let Screen = App;
if (import.meta.env.DEV) {
  if (query.has("design")) Screen = (await import("./dev/Preview")).Preview;
  if (query.has("workbench")) Screen = (await import("./dev/WorkbenchPreview")).WorkbenchPreview;
}

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queries}>
      <TooltipProvider delayDuration={400}><Screen /></TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
);
