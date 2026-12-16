/* autocruise studio entry point — URL hash routing, unsaved guard & live replay sync */

import { $, $$, api, confirmDiscardIfDirty, esc, state, toast } from "./js/core.js";
import {
  initJobControls,
  pollStatus,
  setJobDoneHandler,
  setJobOpenRunHandler,
  setJobUpdateHandler,
} from "./js/jobs.js";
import { initFlywheelView, loadFlywheel } from "./js/views/flywheel.js";
import { initHealsView, loadHeals, setJumpToRunHandler } from "./js/views/heals.js";
import { initRunsView, loadRuns, openRunDetail, showRunsOverview } from "./js/views/runs.js";
import {
  initScenariosView,
  loadScenarios,
  renderStoryboard,
  saveActiveScenario,
  undoLastChange,
} from "./js/views/scenarios.js";

function activateViewDom(view) {
  state.view = view;
  $$(".nav-tab").forEach((b) => {
    const active = b.dataset.view === view;
    b.classList.toggle("is-active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
  });
  $$(".view").forEach((sec) => {
    sec.classList.toggle("is-active", sec.id === `view-${view}`);
  });
}

function switchView(view, { updateHash = true } = {}) {
  if (view !== state.view && state.view === "scenarios" && !confirmDiscardIfDirty()) {
    return;
  }
  activateViewDom(view);
  if (updateHash) {
    const nextHash =
      view === "scenarios" && state.activeScenarioFile
        ? `#/scenarios/${encodeURIComponent(state.activeScenarioFile)}`
        : `#/${view}`;
    history.replaceState(null, "", nextHash);
  }
  if (view === "scenarios") loadScenarios();
  if (view === "runs") {
    showRunsOverview();
    loadRuns();
  }
  if (view === "heals") loadHeals();
  if (view === "flywheel") loadFlywheel();
}

async function applyHashRoute() {
  const raw = (location.hash || "").replace(/^#\/?/, "");
  if (!raw) {
    activateViewDom("scenarios");
    await loadScenarios();
    return;
  }
  const [section, ...rest] = raw.split("/");
  const param = rest.length ? decodeURIComponent(rest.join("/")) : null;

  if (section === "scenarios") {
    activateViewDom("scenarios");
    await loadScenarios(param);
  } else if (section === "runs") {
    activateViewDom("runs");
    await loadRuns();
    if (param) {
      await openRunDetail(param);
    } else {
      showRunsOverview();
    }
  } else if (section === "heals") {
    activateViewDom("heals");
    await loadHeals();
  } else if (section === "flywheel") {
    activateViewDom("flywheel");
    await loadFlywheel();
  } else {
    activateViewDom("scenarios");
    await loadScenarios();
  }
}

async function loadProjects() {
  const sel = $("#project-switcher");
  if (!sel) return;
  try {
    const data = await api("/api/projects");
    const projects = data.projects || [];
    sel.innerHTML = projects
      .map(
        (p) =>
          `<option value="${esc(p.path)}"${p.path === data.current?.path ? " selected" : ""}>${esc(p.name)}</option>`,
      )
      .join("");
  } catch {
    // ignore
  }
}

function init() {
  $$(".nav-tab").forEach((btn) =>
    btn.addEventListener("click", () => switchView(btn.dataset.view)),
  );

  const projSel = $("#project-switcher");
  if (projSel) {
    projSel.addEventListener("change", async (e) => {
      if (!confirmDiscardIfDirty()) {
        await loadProjects();
        return;
      }
      try {
        const res = await api("/api/projects/select", {
          method: "POST",
          body: { path: e.target.value },
        });
        state.activeScenarioFile = null;
        state.activeScenario = null;
        state.activeRunRel = null;
        state.activeHealKey = null;
        state.scenarioCache = {};
        toast(`プロジェクトを「${res.current?.name || ""}」に切り替えました`);
        await loadScenarios();
        await loadRuns();
        await loadHeals();
        await loadFlywheel();
      } catch (err) {
        toast(err.message, true);
        await loadProjects();
      }
    });
  }

  initJobControls();
  initScenariosView();
  initRunsView();
  initHealsView();
  initFlywheelView();

  setJumpToRunHandler(async (runRel, stepNo) => {
    activateViewDom("runs");
    await openRunDetail(runRel, stepNo);
  });

  setJobOpenRunHandler(async (runRel) => {
    activateViewDom("runs");
    await loadRuns();
    await openRunDetail(runRel);
  });

  // Backdrop click closes any modal
  $$(".modal").forEach((m) => {
    m.addEventListener("click", (e) => {
      if (e.target === m) m.classList.add("is-hidden");
    });
  });

  // Global keyboard shortcuts: Cmd/Ctrl+S save, Cmd/Ctrl+Z undo, Escape close modals/popover
  window.addEventListener("keydown", (e) => {
    const tag = document.activeElement?.tagName || "";
    const inInput = ["INPUT", "TEXTAREA", "SELECT"].includes(tag);

    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      if (state.view === "scenarios" && state.activeScenarioFile) {
        e.preventDefault();
        saveActiveScenario();
      }
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !e.shiftKey) {
      if (state.view === "scenarios" && !inInput && state.undoStack.length) {
        e.preventDefault();
        undoLastChange();
      }
      return;
    }
    if (e.key === "Escape") {
      const openModals = $$(".modal:not(.is-hidden)");
      if (openModals.length) {
        openModals.forEach((m) => m.classList.add("is-hidden"));
        return;
      }
      const pop = $("#status-popover");
      if (pop && !pop.classList.contains("is-hidden")) {
        pop.classList.add("is-hidden");
      }
    }
  });

  setJobUpdateHandler((job) => {
    if (job.kind === "replay" && state.view === "scenarios") {
      renderStoryboard();
    }
  });

  setJobDoneHandler((job) => {
    if (job.kind === "replay") {
      loadScenarios();
      loadRuns();
      loadHeals();
    } else if (job.kind === "train") {
      loadFlywheel();
    }
  });

  window.addEventListener("hashchange", () => applyHashRoute());
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  pollStatus();
  setInterval(pollStatus, 5000);
  loadProjects();
  loadHeals();
  applyHashRoute();
}

init();
