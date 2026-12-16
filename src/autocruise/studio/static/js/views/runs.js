/* View 2: Run Inspector (Overview Table -> 3-Pane Detail) */

import {
  $,
  $$,
  ACTION_META,
  api,
  describeScenarioStep,
  describeTraceAction,
  esc,
  formatStopReason,
  formatTime,
  inferScreenSize,
  preserveScroll,
  sourceBadge,
  state,
  statusBadge,
  tierBarHtml,
  toast,
} from "../core.js";

export async function loadRuns() {
  try {
    state.runs = await api("/api/runs");
    renderRunsOverview();
  } catch (err) {
    toast(`実行履歴の取得に失敗: ${err.message}`, true);
  }
}

export function showRunsOverview() {
  $("#runs-overview").classList.remove("is-hidden");
  $("#runs-detail").classList.add("is-hidden");
  if (state.view === "runs") {
    history.replaceState(null, "", "#/runs");
  }
}

function renderRunsOverview() {
  const wrap = $("#runs-table-wrap");
  const q = (state.runQuery || "").trim().toLowerCase();
  const filtered = state.runs.filter((r) => {
    if (state.runFilter !== "all" && (r.status || "").toLowerCase() !== state.runFilter) {
      return false;
    }
    if (!q) return true;
    const reason = formatStopReason(r.stop_reason).toLowerCase();
    return (
      (r.goal || "").toLowerCase().includes(q) ||
      (r.run_id || "").toLowerCase().includes(q) ||
      reason.includes(q)
    );
  });

  if (!filtered.length) {
    wrap.innerHTML = `<div class="empty-state">該当する実行履歴がありません。</div>`;
    return;
  }

  wrap.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th style="width:92px">結果</th>
          <th>目的 / シナリオ</th>
          <th style="width:90px">ステップ</th>
          <th style="width:200px">判断の内訳 (S0 / S1 / S2)</th>
          <th style="width:110px">日時</th>
        </tr>
      </thead>
      <tbody>
        ${filtered
          .map((r) => {
            const failMsg =
              (r.status || "").toLowerCase() === "failed" ? formatStopReason(r.stop_reason) : "";
            return `<tr class="is-clickable" data-open-run="${esc(r.rel_path)}">
              <td>${statusBadge(r.status, r.quality)}</td>
              <td>
                <div style="font-weight:500">${esc(r.goal || r.run_id)}</div>
                ${failMsg ? `<div class="fail-reason-inline" title="${esc(r.stop_reason || "")}">原因: ${esc(failMsg)}</div>` : ""}
                <div class="mono muted" style="font-size:11px">${esc(r.run_id)}</div>
              </td>
              <td class="mono">${r.steps} 歩</td>
              <td>
                ${tierBarHtml(r.s0_steps, r.s1_steps, r.s2_steps)}
                <div class="mono muted" style="font-size:11px;margin-top:3px">S0:${r.s0_steps} · S1:${r.s1_steps} · S2:${r.s2_steps}</div>
              </td>
              <td class="mono muted">${formatTime(r.mtime)}</td>
            </tr>`;
          })
          .join("")}
      </tbody>
    </table>
  `;

  wrap.querySelectorAll("[data-open-run]").forEach((tr) => {
    tr.addEventListener("click", () => openRunDetail(tr.dataset.openRun));
  });
}

export async function openRunDetail(relPath, initialStepNo = null) {
  try {
    if (!state.runs.length) {
      state.runs = await api("/api/runs");
    }
    const data = await api(`/api/runs/${encodeURIComponent(relPath).replaceAll("%2F", "/")}/steps`);
    state.activeRunRel = relPath;
    state.activeRunMeta = state.runs.find((r) => r.rel_path === relPath) || null;
    state.activeRunSteps = data.steps || [];
    const isFail = (state.activeRunMeta?.status || "").toLowerCase() === "failed";
    if (initialStepNo != null) {
      const foundIdx = state.activeRunSteps.findIndex((s) => s.step === initialStepNo);
      state.activeStepIdx = foundIdx >= 0 ? foundIdx : 0;
    } else {
      state.activeStepIdx = isFail && state.activeRunSteps.length > 0 ? state.activeRunSteps.length - 1 : 0;
    }

    $("#runs-overview").classList.add("is-hidden");
    $("#runs-detail").classList.remove("is-hidden");
    history.replaceState(null, "", `#/runs/${encodeURIComponent(relPath)}`);

    $("#detail-run-goal").textContent = state.activeRunMeta?.goal || relPath;
    $("#detail-run-badge").innerHTML = statusBadge(state.activeRunMeta?.status, state.activeRunMeta?.quality);
    const meta = state.activeRunMeta;
    $("#detail-run-id").textContent = [
      meta?.run_id,
      meta?.attempts > 1 && `${meta.attempts} attempts`,
      meta?.verification?.skipped && `${meta.verification.skipped} skipped`,
      ...(meta?.quality?.violations || []),
    ].filter(Boolean).join(" · ");

    const failBanner = $("#detail-fail-banner");
    const failMsg = isFail ? formatStopReason(state.activeRunMeta?.stop_reason) : "";
    if (isFail && failMsg) {
      failBanner.innerHTML = `<strong>失敗の原因:</strong> <span>${esc(failMsg)}</span>`;
      failBanner.classList.remove("is-hidden");
    } else {
      failBanner.classList.add("is-hidden");
    }

    renderRunSteps();
    renderInspectorStep();
  } catch (err) {
    toast(`ステップ詳細の読み込みに失敗: ${err.message}`, true);
  }
}

function renderRunSteps() {
  const list = $("#run-steps-list");
  const steps = state.activeRunSteps;
  $("#run-steps-summary").textContent = `全 ${steps.length} ステップ`;

  preserveScroll(list, () => {
    list.innerHTML = steps
      .map((st, idx) => {
        const sel = idx === state.activeStepIdx ? " is-selected" : "";
        const d = st.decision || {};
        return `<div class="list-row${sel}" data-step-select="${idx}">
          <div class="row-top">
            <span class="row-title"><span class="mono muted">#${String(st.step).padStart(2, "0")}</span> ${esc(describeTraceAction(st))}</span>
          </div>
          <div class="row-meta">
            ${sourceBadge(d.source)}
            <span class="mono">${Math.round(d.latency_ms || 0)} ms</span>
            ${d.escalation_reason ? `<span class="badge badge-s2">修復</span>` : ""}
            ${st.action_error ? `<span class="badge badge-fail">エラー</span>` : ""}
          </div>
        </div>`;
      })
      .join("");
  });

  list.querySelectorAll("[data-step-select]").forEach((el) => {
    el.addEventListener("click", () => {
      state.activeStepIdx = Number(el.dataset.stepSelect);
      renderRunSteps();
      renderInspectorStep();
    });
  });
}

function renderInspectorStep() {
  const st = state.activeRunSteps[state.activeStepIdx];
  const stage = $("#inspector-stage");
  const tele = $("#inspector-telemetry");

  $("#btn-step-prev").disabled = state.activeStepIdx <= 0;
  $("#btn-step-next").disabled = state.activeStepIdx >= state.activeRunSteps.length - 1;

  if (!st) {
    stage.innerHTML = `<div class="empty-state">ステップがありません</div>`;
    tele.innerHTML = "";
    return;
  }

  const d = st.decision || {};
  const act = d.action || {};
  const runUrlBase = `/api/runs/${encodeURIComponent(state.activeRunRel).replaceAll("%2F", "/")}`;
  const imgUrl = `${runUrlBase}/${st.image}`;

  $("#inspector-frame-title").textContent = `ステップ #${String(st.step).padStart(2, "0")} — ${describeTraceAction(st)}`;
  stage.innerHTML = `<img src="${esc(imgUrl)}" alt="Step ${st.step}" /><div id="inspector-overlay" class="phone-overlay"></div>`;

  const ov = $("#inspector-overlay");
  if ($("#inspector-overlay-toggle").checked) {
    const els = st.elements || [];
    const { maxW, maxH } = inferScreenSize(els);
    if (act.kind === "tap" && act.target != null) {
      const targetEl = els.find((e) => e.index === act.target) || els[act.target];
      if (targetEl?.frame) {
        const f = targetEl.frame;
        const fw = f.width ?? f.w ?? 0;
        const fh = f.height ?? f.h ?? 0;
        const box = document.createElement("div");
        box.className = "tap-box";
        box.style.left = `${(f.x / maxW) * 100}%`;
        box.style.top = `${(f.y / maxH) * 100}%`;
        box.style.width = `${(fw / maxW) * 100}%`;
        box.style.height = `${(fh / maxH) * 100}%`;
        ov.appendChild(box);
      }
    } else if (act.kind === "tap_xy" && act.x != null && act.y != null) {
      const dot = document.createElement("div");
      dot.className = "tap-crosshair";
      dot.style.left = `${(act.x / maxW) * 100}%`;
      dot.style.top = `${(act.y / maxH) * 100}%`;
      ov.appendChild(dot);
    }
  }

  const probs = Object.entries(d.action_probabilities || {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6);

  const probsHtml = probs.length
    ? probs
        .map(
          ([k, v]) => `<div class="prob-row">
            <span class="mono">${esc(k)}</span>
            <div class="prob-track"><div class="prob-fill" style="width:${Math.round(v * 100)}%"></div></div>
            <span class="mono muted">${(v * 100).toFixed(1)}%</span>
          </div>`,
        )
        .join("")
    : `<div class="muted" style="font-size:12px">このステップには確率分布が記録されていません（確定再生など）。</div>`;

  const isLastStep = state.activeStepIdx === state.activeRunSteps.length - 1;
  const runFailed = (state.activeRunMeta?.status || "").toLowerCase() === "failed";
  const stopReasonText = isLastStep && runFailed ? formatStopReason(state.activeRunMeta?.stop_reason) : "";

  tele.innerHTML = `
    ${st.action_error ? `<div class="error-callout"><strong>操作エラー:</strong> ${esc(st.action_error)}</div>` : ""}
    ${stopReasonText ? `<div class="error-callout"><strong>このステップで終了（失敗）:</strong> ${esc(stopReasonText)}</div>` : ""}
    <div class="summary-callout">
      <div class="summary-callout-title">${esc(describeTraceAction(st))}</div>
      <div class="row-meta">${sourceBadge(d.source)} <span class="mono">${Math.round(d.latency_ms || 0)} ms</span></div>
    </div>

    <div class="kv-grid">
      <div class="kv-k">目的</div><div class="kv-v">${esc(st.goal || "-")}</div>
      <div class="kv-k">アプリ</div><div class="kv-v mono">${esc(st.current_app || "-")}</div>
      ${d.escalation_reason ? `<div class="kv-k">エスカレーション</div><div class="kv-v"><span class="badge badge-s2">${esc(d.escalation_reason)}</span></div>` : ""}
      ${d.s2_reasoning ? `<div class="kv-k">大型AIの理由</div><div class="kv-v">${esc(d.s2_reasoning)}</div>` : ""}
    </div>

    ${
      d.done_probability != null
        ? `<div class="section-label">完了判定の確信度</div>
           <div class="prob-row">
             <span>完了 (done)</span>
             <div class="prob-track"><div class="prob-fill prob-fill-s0" style="width:${Math.round(d.done_probability * 100)}%"></div></div>
             <span class="mono muted">${(d.done_probability * 100).toFixed(1)}%</span>
           </div>`
        : ""
    }

    <div class="section-label">高速AIの候補ランキング</div>
    ${probsHtml}

    <details class="mt-sm">
      <summary class="muted text-sm cursor-pointer">この画面の検出要素を表示（${(st.elements || []).length} 件）</summary>
      <div class="inspector-el-box">
        ${(st.elements || [])
          .slice(0, 40)
          .map(
            (e) => `<div class="el-row${act.kind === "tap" && act.target === e.index ? " is-target" : ""}">
              <div class="el-main">
                <div class="el-text"><span class="mono muted">[${e.index}]</span> ${esc(e.text || e.id || "(テキストなし)")}</div>
                <div class="el-sub mono">${esc(e.role || "")}</div>
              </div>
            </div>`,
          )
          .join("")}
      </div>
    </details>

    ${
      d.escalation_reason || d.source === "s2" || act.kind === "tap"
        ? `<div class="inspector-action-box">
            <strong class="text-sm">このステップを反映・学習に活かす</strong>
            <div class="pane-actions">
              <button class="btn btn-xs btn-s1" id="btn-insp-approve" type="button">学習データ承認</button>
              <button class="btn btn-xs" id="btn-insp-ignore" type="button">無視</button>
            </div>
            ${
              act.kind === "tap" && state.scenarios.length
                ? `<div class="form-row">
                    <label>シナリオに反映</label>
                    <select class="input" id="insp-patch-sc">
                      ${state.scenarios
                        .filter((s) => !s.error)
                        .map((s) => `<option value="${esc(s.file)}">${esc(s.name || s.file)}</option>`)
                        .join("")}
                    </select>
                  </div>
                  <div class="form-row">
                    <select class="input" id="insp-patch-step"><option value="0">ステップ読み込み中...</option></select>
                  </div>
                  <div><button class="btn btn-xs btn-s0" id="btn-insp-patch" type="button">このタップ対象をシナリオに反映</button></div>`
                : ""
            }
          </div>`
        : ""
    }
  `;

  const healKey = `${state.activeRunRel}#${st.step}`;
  const approveBtn = $("#btn-insp-approve");
  if (approveBtn) {
    approveBtn.addEventListener("click", async () => {
      try {
        await api("/api/heals/action", { method: "POST", body: { key: healKey, decision: "approved" } });
        toast("学習データとして承認しました");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }
  const ignoreBtn = $("#btn-insp-ignore");
  if (ignoreBtn) {
    ignoreBtn.addEventListener("click", async () => {
      try {
        await api("/api/heals/action", { method: "POST", body: { key: healKey, decision: "ignored" } });
        toast("無視に設定しました");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }
  const scSel = $("#insp-patch-sc");
  const stSel = $("#insp-patch-step");
  if (scSel && stSel) {
    const loadStepsInto = async (fn) => {
      if (!state.scenarioCache[fn]) {
        const dSc = await api(`/api/scenarios/${encodeURIComponent(fn)}`);
        state.scenarioCache[fn] = dSc.scenario;
      }
      const scSteps = state.scenarioCache[fn]?.steps || [];
      stSel.innerHTML = scSteps
        .map(
          (x, i) =>
            `<option value="${i}">#${String(i + 1).padStart(2, "0")} [${ACTION_META[x.action]?.label || x.action}] ${esc(describeScenarioStep(x))}</option>`,
        )
        .join("");
    };
    loadStepsInto(scSel.value);
    scSel.addEventListener("change", () => loadStepsInto(scSel.value));
    $("#btn-insp-patch").addEventListener("click", async () => {
      try {
        const res = await api("/api/heals/action", {
          method: "POST",
          body: {
            key: healKey,
            decision: "patched",
            scenario_name: scSel.value,
            step_index: Number(stSel.value || 0),
          },
        });
        toast(res.patched ? `${res.patched} に反映しました` : "反映しました");
      } catch (err) {
        toast(err.message, true);
      }
    });
  }
}

export function initRunsView() {
  $("#btn-refresh-runs").addEventListener("click", loadRuns);
  $("#btn-runs-back").addEventListener("click", showRunsOverview);
  $("#runs-search").addEventListener("input", (e) => {
    state.runQuery = e.target.value;
    renderRunsOverview();
  });
  $$("[data-run-filter]").forEach((b) => {
    b.addEventListener("click", () => {
      state.runFilter = b.dataset.runFilter;
      $$("[data-run-filter]").forEach((x) => x.classList.toggle("is-active", x === b));
      renderRunsOverview();
    });
  });
  $("#inspector-overlay-toggle").addEventListener("change", renderInspectorStep);
  $("#btn-step-prev").addEventListener("click", () => {
    if (state.activeStepIdx > 0) {
      state.activeStepIdx -= 1;
      renderRunSteps();
      renderInspectorStep();
    }
  });
  $("#btn-step-next").addEventListener("click", () => {
    if (state.activeStepIdx < state.activeRunSteps.length - 1) {
      state.activeStepIdx += 1;
      renderRunSteps();
      renderInspectorStep();
    }
  });

  window.addEventListener("keydown", (e) => {
    if (state.view !== "runs" || $("#runs-detail").classList.contains("is-hidden")) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      if (state.activeStepIdx > 0) {
        e.preventDefault();
        state.activeStepIdx -= 1;
        renderRunSteps();
        renderInspectorStep();
      }
    } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      if (state.activeStepIdx < state.activeRunSteps.length - 1) {
        e.preventDefault();
        state.activeStepIdx += 1;
        renderRunSteps();
        renderInspectorStep();
      }
    } else if (e.key === "Escape") {
      showRunsOverview();
    }
  });
}
