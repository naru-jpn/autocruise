/* View 1: Scenario Workspace, Live Device, Compile Modal & Missing-ID Report Modal */

import {
  $,
  $$,
  actionPill,
  api,
  confirmDiscardIfDirty,
  describeScenarioStepHtml,
  esc,
  formatLabelHtml,
  inferScreenSize,
  isDeniedText,
  isResourceLabel,
  preserveScroll,
  state,
  statusBadge,
  stepLintInfo,
  toast,
} from "../core.js";
import { pollStatus, trackJob } from "../jobs.js";
import { loadRuns } from "./runs.js";

function markDirty(isDirty = true) {
  state.dirty = isDirty;
  $("#sc-unsaved-dot").classList.toggle("is-hidden", !isDirty);
}

function updateUndoButton() {
  const btn = $("#btn-undo-step");
  if (btn) btn.disabled = !state.undoStack.length;
}

function pushUndo() {
  if (!state.activeScenario) return;
  state.undoStack.push({
    stepsJson: JSON.stringify(state.activeScenario.steps || []),
    selectedIdx: state.selectedStepIdx,
  });
  if (state.undoStack.length > 30) state.undoStack.shift();
  updateUndoButton();
}

export function undoLastChange() {
  if (!state.activeScenario || !state.undoStack.length) return false;
  const snap = state.undoStack.pop();
  state.activeScenario.steps = JSON.parse(snap.stepsJson);
  state.selectedStepIdx = Math.min(snap.selectedIdx, Math.max(0, state.activeScenario.steps.length - 1));
  markDirty(true);
  updateUndoButton();
  renderScenarioHeaderAndSettings();
  renderStoryboard();
  renderStepInspector();
  toast("直前の変更を元に戻しました");
  return true;
}

function setSidebarCollapsed(collapsed) {
  state.sidebarCollapsed = Boolean(collapsed);
  $(".scenarios-layout").classList.toggle("is-sidebar-collapsed", state.sidebarCollapsed);
  $("#btn-toggle-sidebar").classList.toggle("btn-primary", !state.sidebarCollapsed);
}

export function toggleDevicePanel(open) {
  const next = typeof open === "boolean" ? open : !state.devicePanelOpen;
  state.devicePanelOpen = next;
  $("#device-slideover").classList.toggle("is-hidden", !next);
  $(".scenarios-layout").classList.toggle("has-device", next);
  $("#btn-toggle-device").classList.toggle("btn-primary", next);
  if (next) {
    if (!state.sidebarCollapsed) {
      state.sidebarAutoCollapsed = true;
      setSidebarCollapsed(true);
    }
    if (!state.liveObs) refreshLiveDevice();
  } else if (state.sidebarAutoCollapsed) {
    state.sidebarAutoCollapsed = false;
    setSidebarCollapsed(false);
  }
}

export async function loadScenarios(preferredFile = null) {
  try {
    state.scenarios = await api("/api/scenarios");
    renderScenarioList();
    const target =
      preferredFile ||
      (!state.activeScenarioFile && state.scenarios.length > 0 && !state.scenarios[0].error
        ? state.scenarios[0].file
        : null);
    if (target) {
      await openScenario(target, { skipDirtyCheck: true });
    }
  } catch (err) {
    toast(`シナリオ一覧の取得に失敗: ${err.message}`, true);
  }
}

function renderScenarioList() {
  const container = $("#scenario-list");
  const q = (state.scenarioQuery || "").trim().toLowerCase();
  const filtered = state.scenarios.filter((sc) => {
    if (!q) return true;
    return (
      (sc.name || "").toLowerCase().includes(q) ||
      (sc.file || "").toLowerCase().includes(q) ||
      (sc.app || "").toLowerCase().includes(q)
    );
  });
  if (!filtered.length) {
    container.innerHTML = `<div class="empty-state">${state.scenarios.length ? "一致するシナリオがありません。" : "シナリオがありません。<br/>「+ 新規」か「履歴から生成」で作成してください。"}</div>`;
    return;
  }
  container.innerHTML = filtered
    .map((sc) => {
      const sel = sc.file === state.activeScenarioFile ? " is-selected" : "";
      const latest = sc.latest_run ? statusBadge(sc.latest_run.status, sc.latest_run.quality) : "";
      return `<div class="list-row${sel}" data-sc-file="${esc(sc.file)}">
        <div class="row-top">
          <span class="row-title">${esc(sc.name || sc.file)}</span>
          ${latest}
        </div>
        <div class="row-meta">
          <span>${sc.step_count ?? 0} ステップ</span>
          ${sc.lint?.weak ? `<span class="badge badge-s2">要改善 ${sc.lint.weak}</span>` : ""}
          ${sc.platform ? `<span class="mono">${esc(sc.platform.toUpperCase())}</span>` : ""}
        </div>
      </div>`;
    })
    .join("");

  container.querySelectorAll("[data-sc-file]").forEach((el) => {
    el.addEventListener("click", () => openScenario(el.dataset.scFile));
  });
}

export async function openScenario(filename, { skipDirtyCheck = false } = {}) {
  if (!skipDirtyCheck && filename !== state.activeScenarioFile && !confirmDiscardIfDirty()) {
    return;
  }
  try {
    const data = await api(`/api/scenarios/${encodeURIComponent(filename)}`);
    state.activeScenarioFile = data.file;
    state.activeScenario = data.scenario;
    state.scenarioSource = data.raw;
    state.activeScenarioLint = data.lint || null;
    state.scenarioCache[data.file] = data.scenario;
    state.selectedStepIdx = 0;
    state.pickingTarget = null;
    state.undoStack = [];
    updateUndoButton();
    markDirty(false);
    if (state.view === "scenarios") {
      history.replaceState(null, "", `#/scenarios/${encodeURIComponent(data.file)}`);
    }
    renderScenarioList();
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
    updatePickBanner();
  } catch (err) {
    toast(`シナリオの読み込みに失敗: ${err.message}`, true);
  }
}

function renderScenarioHeaderAndSettings() {
  const sc = state.activeScenario;
  const has = Boolean(sc);
  $("#btn-open-report").disabled = !has;
  $("#btn-toggle-settings").disabled = !has;
  $("#btn-replay-scenario").disabled = !has;
  $("#btn-save-scenario").disabled = !has;
  $("#btn-insert-step").disabled = !has;

  if (!sc) {
    $("#sc-title").textContent = "シナリオを選択してください";
    $("#sc-meta-pills").innerHTML = "";
    return;
  }

  $("#sc-title").textContent = sc.name || state.activeScenarioFile;
  const pills = [];
  if (sc.app) pills.push(`<span class="badge badge-neutral mono">${esc(sc.app)}</span>`);
  if (sc.platform) pills.push(`<span class="badge badge-neutral mono">${esc(sc.platform.toUpperCase())}</span>`);
  const weakCount = (sc.steps || []).filter((s, i) => stepLintInfo(s, i).health === "weak").length;
  if (weakCount > 0) {
    pills.push(`<span class="badge badge-s2" title="座標依存など機種差で壊れやすいステップがあります">要改善 ${weakCount}件</span>`);
  } else if ((sc.steps || []).length > 0) {
    pills.push(`<span class="badge badge-pass">堅牢</span>`);
  }
  if (sc.strict_locators) pills.push(`<span class="badge badge-s0">strict</span>`);
  pills.push(`<span class="muted mono">${esc(state.activeScenarioFile)}</span>`);
  $("#sc-meta-pills").innerHTML = pills.join("");

  $("#sc-meta-name").value = sc.name || "";
  $("#sc-meta-app").value = sc.app || "";
  $("#sc-meta-platform").value = sc.platform || "";

  $("#sc-meta-vars").value = Object.entries(sc.vars || {})
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");
}

export function renderStoryboard() {
  const sc = state.activeScenario;
  const list = $("#sc-storyboard");
  if (!sc) {
    list.innerHTML = `<div class="empty-state">左のリストからシナリオを選ぶと、操作手順が一覧表示されます。</div>`;
    return;
  }
  const steps = sc.steps || [];
  $("#sc-steps-count").textContent = `全 ${steps.length} ステップ`;

  if (!steps.length) {
    list.innerHTML = `<div class="empty-state">ステップがまだありません。<br/>「+ ステップ追加」するか、「実機画面」から操作を録画できます。</div>`;
    return;
  }

  if (state.selectedStepIdx >= steps.length) {
    state.selectedStepIdx = Math.max(0, steps.length - 1);
  }

  const liveMap =
    state.liveReplayScenario === state.activeScenarioFile ? state.liveReplaySteps || {} : {};
  $("#btn-clear-live-badges").classList.toggle("is-hidden", Object.keys(liveMap).length === 0);

  preserveScroll(list, () => {
    list.innerHTML = steps
      .map((st, idx) => {
        const sel = idx === state.selectedStepIdx ? " is-selected" : "";
        const isAssert = st.action === "assert" ? " is-assert" : "";
        const lint = stepLintInfo(st, idx);
        const weakCls = lint.health === "weak" ? " is-weak" : "";
        const live = liveMap[idx] || liveMap[String(idx)];
        const liveCls = live ? ` is-live-${live.status}` : "";
        const liveBadge = live
          ? live.status === "running"
            ? `<span class="badge badge-s1">実行中</span>`
            : live.status === "passed"
              ? `<span class="badge badge-pass">✓ ${esc((live.source || "s0").toUpperCase())} ${live.latency_ms}ms</span>`
              : live.status === "recovered"
                ? `<span class="badge badge-s2">修復 ${esc((live.source || "s1").toUpperCase())}</span>`
                : `<span class="badge badge-fail">失敗</span>`
          : "";
        const healthBadge =
          lint.health === "weak"
            ? `<span class="badge badge-s2" title="${esc(lint.message)}">${esc(lint.label)}</span>`
            : lint.label === "ID"
              ? `<span class="badge badge-s0" title="accessibilityIdentifier (id) で指定済み">ID</span>`
              : lint.label === "Canvas"
                ? `<span class="badge badge-neutral">Canvas</span>`
                : "";
        return `<div class="story-row${sel}${isAssert}${weakCls}${liveCls}" data-story-idx="${idx}">
          <span class="story-num">${String(idx + 1).padStart(2, "0")}</span>
          <div>${actionPill(st.action)}</div>
          <div class="story-main">
            <div class="story-target">${describeScenarioStepHtml(st)} ${healthBadge} ${liveBadge}</div>
            ${st.intent ? `<div class="story-intent">${esc(st.intent)}</div>` : ""}
          </div>
          <div class="story-ops">
            <button class="btn btn-xs" data-op="insert" type="button" title="この下にステップを挿入">+</button>
            <button class="btn btn-xs" data-op="up" type="button" title="上へ移動" ${idx === 0 ? "disabled" : ""}>↑</button>
            <button class="btn btn-xs" data-op="down" type="button" title="下へ移動" ${idx === steps.length - 1 ? "disabled" : ""}>↓</button>
            <button class="btn btn-xs" data-op="del" type="button" title="削除">×</button>
          </div>
        </div>`;
      })
      .join("");
  });

  list.querySelectorAll(".story-row").forEach((row) => {
    const idx = Number(row.dataset.storyIdx);
    row.addEventListener("click", (e) => {
      const opBtn = e.target.closest("[data-op]");
      if (opBtn) {
        e.stopPropagation();
        const op = opBtn.dataset.op;
        pushUndo();
        if (op === "insert") {
          steps.splice(idx + 1, 0, { action: "tap", intent: "", locator: { text: "" } });
          state.selectedStepIdx = idx + 1;
        } else if (op === "up" && idx > 0) {
          [steps[idx - 1], steps[idx]] = [steps[idx], steps[idx - 1]];
          state.selectedStepIdx = idx - 1;
        } else if (op === "down" && idx < steps.length - 1) {
          [steps[idx + 1], steps[idx]] = [steps[idx], steps[idx + 1]];
          state.selectedStepIdx = idx + 1;
        } else if (op === "del") {
          steps.splice(idx, 1);
          state.selectedStepIdx = Math.min(state.selectedStepIdx, Math.max(0, steps.length - 1));
          toast(`ステップ #${idx + 1} を削除しました`, false, {
            label: "元に戻す",
            onClick: () => undoLastChange(),
          });
        }
        markDirty(true);
        renderScenarioHeaderAndSettings();
        renderStoryboard();
        renderStepInspector();
        return;
      }
      state.selectedStepIdx = idx;
      renderStoryboard();
      renderStepInspector();
    });
  });
}

function renderStepInspector() {
  const box = $("#right-panel-edit");
  const sc = state.activeScenario;
  if (!sc || !sc.steps?.length) {
    box.innerHTML = `<div class="empty-state">ステップを選択すると詳細を編集できます。</div>`;
    return;
  }
  const idx = state.selectedStepIdx;
  const st = sc.steps[idx];
  if (!st) return;

  if (st.condition || st.secret || st.action === "include") {
    const value = st.condition || (st.secret ? { secret: st.secret } : { include: st.include, with: st.arguments });
    box.innerHTML = `<pre class="mono">${esc(JSON.stringify(value, null, 2))}</pre><button class="btn" id="edit-complex" type="button">Edit YAML / JSON</button>`;
    $("#edit-complex").addEventListener("click", () => $("#edit-source").click());
    return;
  }
  const loc = st.locator || {};
  const exp = st.expect || {};
  const lint = stepLintInfo(st, idx);
  const anyText = (exp.any_text || []).join("\n");
  const allText = (exp.all_text || []).join("\n");
  const notText = (exp.not_text || []).join("\n");
  const allId = (exp.all_id || []).join("\n");
  const hasLayoutCheck = Boolean(exp.layout_check);

  box.innerHTML = `
    ${lint.health === "weak" ? `<div class="warn-callout"><strong>⚠ ${esc(lint.label)}:</strong> ${esc(lint.message)}</div>` : ""}
    <div class="editor-section">
      <div class="editor-section-head">
        <span class="editor-section-title">ステップ #${String(idx + 1).padStart(2, "0")} の基本情報</span>
        <button class="btn btn-xs btn-ghost-danger" id="btn-del-current-step" type="button">このステップを削除</button>
      </div>
      <div class="form-stack">
        <div class="form-row">
          <label>操作の種類</label>
          <select class="input" id="ed-action">
            <option value="tap"${st.action === "tap" ? " selected" : ""}>タップ（ボタン・要素）</option>
            <option value="assert"${st.action === "assert" ? " selected" : ""}>画面確認（L0/L1 決定論チェック）</option>
            <option value="wait_for"${st.action === "wait_for" ? " selected" : ""}>表示待ち（wait_for）</option>
            <option value="ai_assert"${st.action === "ai_assert" ? " selected" : ""}>AI視覚確認（L3 VLM 検証）</option>
            <option value="scroll_down"${st.action === "scroll_down" ? " selected" : ""}>下にスクロール</option>
            <option value="scroll_up"${st.action === "scroll_up" ? " selected" : ""}>上にスクロール</option>
            <option value="back"${st.action === "back" ? " selected" : ""}>戻る</option>
            <option value="type"${st.action === "type" ? " selected" : ""}>テキスト入力</option>
            <option value="tap_xy"${st.action === "tap_xy" ? " selected" : ""}>座標タップ</option>
          </select>
        </div>
        <div class="form-row">
          <label>この操作の意図（人間向けメモ・AI修復時のヒント）</label>
          <input class="input" id="ed-intent" value="${esc(st.intent || "")}" placeholder="例: ホームタブに戻る" />
        </div>
      </div>
    </div>

    ${
      st.action === "tap"
        ? `<div class="editor-section">
            <div class="editor-section-head">
              <span class="editor-section-title">タップする対象</span>
              <button class="btn btn-xs btn-s1" id="btn-pick-locator" type="button">実機画面から選ぶ</button>
            </div>
            <div class="form-stack">
              <div class="form-row">
                <label>表示テキスト / 要素ラベル（アイコン名含む） ${isResourceLabel(loc.text) ? `<span class="badge badge-icon">アイコン</span>` : ""}</label>
                <input class="input" id="ed-loc-text" value="${esc(loc.text || "")}" placeholder="例: ホーム / ic_event_ranking" />
              </div>
              <details>
                <summary class="muted" style="font-size:12px;cursor:pointer">詳細な識別情報（ID / Role / Selector）</summary>
                <div class="form-stack" style="margin-top:8px">
                  <div class="form-row-2">
                    <div class="form-row"><label>ID</label><input class="input mono" id="ed-loc-id" value="${esc(loc.id || "")}" /></div>
                    <div class="form-row"><label>Role</label><input class="input mono" id="ed-loc-role" value="${esc(loc.role || "")}" /></div>
                  </div>
                  <div class="form-row"><label>Selector</label><input class="input mono" id="ed-loc-selector" value="${esc(loc.selector || "")}" /></div>
                </div>
              </details>
            </div>
          </div>`
        : st.action === "tap_xy"
          ? `<div class="editor-section">
              <div class="editor-section-head"><span class="editor-section-title">タップ座標と理由</span></div>
              <div class="form-stack">
                <div class="form-row-2">
                  <div class="form-row"><label>X</label><input class="input mono" id="ed-x" type="number" value="${esc(st.x ?? "")}" /></div>
                  <div class="form-row"><label>Y</label><input class="input mono" id="ed-y" type="number" value="${esc(st.y ?? "")}" /></div>
                </div>
                <div class="form-row">
                  <label>座標指定を使う理由</label>
                  <select class="input" id="ed-tap-xy-reason">
                    <option value="missing_id"${st.tap_xy_reason !== "canvas" ? " selected" : ""}>ID未設定（要改善・アプリ側ID付与を推奨）</option>
                    <option value="canvas"${st.tap_xy_reason === "canvas" ? " selected" : ""}>Canvas / ゲーム領域（意図的な座標指定）</option>
                  </select>
                </div>
              </div>
            </div>`
          : st.action === "type"
            ? `<div class="editor-section">
                <div class="editor-section-head"><span class="editor-section-title">入力するテキスト</span></div>
                <div class="form-row">
                  <label>テキスト（\${変数名} が使えます）</label>
                  <input class="input" id="ed-text" value="${esc(st.text || "")}" />
                </div>
              </div>`
            : st.action === "wait_for"
              ? `<div class="editor-section">
                  <div class="editor-section-head"><span class="editor-section-title">待機設定</span></div>
                  <div class="form-row-2">
                    <div class="form-row"><label>タイムアウト（秒）</label><input class="input mono" id="ed-timeout" type="number" step="0.5" min="0.5" value="${esc(st.timeout_sec ?? 5)}" /></div>
                    <div class="form-row"><label>確認間隔（秒）</label><input class="input mono" id="ed-poll" type="number" step="0.1" min="0.1" value="${esc(st.poll_interval_sec ?? 0.5)}" /></div>
                  </div>
                </div>`
              : st.action === "ai_assert"
                ? `<div class="editor-section">
                    <div class="editor-section-head"><span class="editor-section-title">AI視覚検証の観点（L3 VLM）</span></div>
                    <div class="form-row">
                      <label>自然言語の合否基準（--ai-assert on 時に実行されます）</label>
                      <textarea class="input" id="ed-prompt" rows="3" placeholder="例: サムネイル画像が正常に表示され、文字被りやローディング固着がないこと">${esc(st.prompt || "")}</textarea>
                    </div>
                  </div>`
                : ""
    }

    <div class="editor-section">
      <div class="editor-section-head">
        <span class="editor-section-title">${st.action === "assert" ? "この画面にあるべき要素（表示文字 / アイコン名）" : "操作後の画面確認（表示文字 / アイコン名・任意）"}</span>
        <button class="btn btn-xs" id="btn-pick-expect" type="button">実機画面から追加</button>
      </div>
      <div class="form-stack">
        <div class="form-row">
          <label>いずれかが存在すること（1行に1つ。表示文字またはアイコン識別名）</label>
          <textarea class="input" id="ed-exp-any" rows="3" placeholder="例:\nまいにち配信\nおすすめ">${esc(anyText)}</textarea>
        </div>
        <details ${(allText || notText || allId || hasLayoutCheck) ? "open" : ""}>
          <summary class="muted text-sm cursor-pointer">高度な条件（ID指定 / 必須・禁止テキスト / L1レイアウト異常検知）</summary>
          <div class="form-stack mt-sm">
            <div class="form-row"><label>必須 ID（accessibilityIdentifier・1行に1つ）</label><textarea class="input mono" id="ed-exp-all-id" rows="2">${esc(allId)}</textarea></div>
            <div class="form-row"><label>すべて表示されていること（1行に1つ）</label><textarea class="input" id="ed-exp-all" rows="2">${esc(allText)}</textarea></div>
            <div class="form-row"><label>表示されていてはいけない文字（1行に1つ）</label><textarea class="input" id="ed-exp-not" rows="2">${esc(notText)}</textarea></div>
            <label class="toggle-inline">
              <input type="checkbox" id="ed-exp-layout" ${hasLayoutCheck ? "checked" : ""} />
              <span>L1 レイアウト異常検知（空白画面・要素の重なりを自動チェック）</span>
            </label>
          </div>
        </details>
      </div>
    </div>
  `;

  const syncExpect = () => {
    const splitLines = (v) => v.split("\n").map((s) => s.trim()).filter(Boolean);
    const layoutOn = Boolean($("#ed-exp-layout")?.checked);
    const next = {
      app: st.expect?.app || "",
      all_id: splitLines($("#ed-exp-all-id").value),
      any_id: st.expect?.any_id || [],
      not_id: st.expect?.not_id || [],
      any_text: splitLines($("#ed-exp-any").value),
      all_text: splitLines($("#ed-exp-all").value),
      not_text: splitLines($("#ed-exp-not").value),
      min_elements: st.expect?.min_elements || 0,
      layout_check: layoutOn
        ? st.expect?.layout_check || { detect_blank_screen: true, detect_overlap: true }
        : null,
    };
    st.expect =
      next.app ||
      next.all_id.length ||
      next.any_id.length ||
      next.not_id.length ||
      next.any_text.length ||
      next.all_text.length ||
      next.not_text.length ||
      next.layout_check
        ? next
        : null;
    markDirty(true);
    renderStoryboard();
  };

  $("#ed-action").addEventListener("change", (e) => {
    st.action = e.target.value;
    if (st.action === "tap" && !st.locator) st.locator = { text: "" };
    markDirty(true);
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
  });

  $("#ed-intent").addEventListener("input", (e) => {
    st.intent = e.target.value;
    markDirty(true);
    renderStoryboard();
  });

  $("#btn-del-current-step").addEventListener("click", () => {
    pushUndo();
    sc.steps.splice(idx, 1);
    state.selectedStepIdx = Math.min(idx, Math.max(0, sc.steps.length - 1));
    markDirty(true);
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
    toast(`ステップ #${idx + 1} を削除しました`, false, {
      label: "元に戻す",
      onClick: () => undoLastChange(),
    });
  });

  if (st.action === "tap") {
    const bindLoc = (id, key) => {
      $(id).addEventListener("input", (e) => {
        st.locator = st.locator || {};
        st.locator[key] = e.target.value;
        markDirty(true);
        renderScenarioHeaderAndSettings();
        renderStoryboard();
      });
    };
    bindLoc("#ed-loc-text", "text");
    bindLoc("#ed-loc-id", "id");
    bindLoc("#ed-loc-role", "role");
    bindLoc("#ed-loc-selector", "selector");
    $("#btn-pick-locator").addEventListener("click", () => {
      state.pickingTarget = { idx, mode: "locator" };
      setLiveMode("pick");
      toggleDevicePanel(true);
      updatePickBanner();
    });
  } else if (st.action === "tap_xy") {
    $("#ed-x").addEventListener("input", (e) => {
      st.x = e.target.value === "" ? null : Number(e.target.value);
      markDirty(true);
      renderStoryboard();
    });
    $("#ed-y").addEventListener("input", (e) => {
      st.y = e.target.value === "" ? null : Number(e.target.value);
      markDirty(true);
      renderStoryboard();
    });
    $("#ed-tap-xy-reason").addEventListener("change", (e) => {
      st.tap_xy_reason = e.target.value;
      markDirty(true);
      renderScenarioHeaderAndSettings();
      renderStoryboard();
      renderStepInspector();
    });
  } else if (st.action === "type") {
    $("#ed-text").addEventListener("input", (e) => {
      st.text = e.target.value;
      markDirty(true);
      renderStoryboard();
    });
  } else if (st.action === "wait_for") {
    $("#ed-timeout").addEventListener("input", (e) => {
      st.timeout_sec = Number(e.target.value || 5);
      markDirty(true);
      renderStoryboard();
    });
    $("#ed-poll").addEventListener("input", (e) => {
      st.poll_interval_sec = Number(e.target.value || 0.5);
      markDirty(true);
    });
  } else if (st.action === "ai_assert") {
    $("#ed-prompt").addEventListener("input", (e) => {
      st.prompt = e.target.value;
      markDirty(true);
      renderStoryboard();
    });
  }

  $("#ed-exp-all-id").addEventListener("input", syncExpect);
  $("#ed-exp-any").addEventListener("input", syncExpect);
  $("#ed-exp-all").addEventListener("input", syncExpect);
  $("#ed-exp-not").addEventListener("input", syncExpect);
  $("#ed-exp-layout").addEventListener("change", syncExpect);
  $("#btn-pick-expect").addEventListener("click", () => {
    state.pickingTarget = { idx, mode: "expect" };
    setLiveMode("pick");
    toggleDevicePanel(true);
    updatePickBanner();
  });
}

export async function saveActiveScenario() {
  if (!state.activeScenarioFile || !state.activeScenario) return;
  try {
    const res = await api(`/api/scenarios/${encodeURIComponent(state.activeScenarioFile)}`, {
      method: "PUT",
      body: state.activeScenario,
    });
    state.activeScenarioLint = res.lint || null;
    state.scenarioSource = res.raw;
    state.activeScenario = res.scenario || state.activeScenario;
    markDirty(false);
    toast(`保存しました（${res.step_count} ステップ）`);
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
    loadScenarios();
  } catch (err) {
    toast(`保存に失敗: ${err.message}`, true);
  }
}

async function replayActiveScenario() {
  if (!state.activeScenarioFile) return;
  try {
    if (state.dirty) await saveActiveScenario();
    if (state.dirty) return;
    const fallback = $("#sc-replay-fallback").value;
    const res = await api(`/api/scenarios/${encodeURIComponent(state.activeScenarioFile)}/replay`, {
      method: "POST",
      body: { fallback: fallback || null, app: state.activeScenario?.app || null },
    });
    trackJob(res.job_id);
    pollStatus();
  } catch (err) {
    toast(`再生の開始に失敗: ${err.message}`, true);
  }
}

/* ---------------- Live Device ---------------- */

function setLiveMode(mode) {
  state.liveMode = mode;
  $$("[data-live-mode]").forEach((b) => b.classList.toggle("is-active", b.dataset.liveMode === mode));
  $("#live-record-wrap").classList.toggle("is-hidden", mode !== "act");
  if (mode !== "pick") {
    state.pickingTarget = null;
    updatePickBanner();
  }
  renderLiveElements();
}

function updatePickBanner() {
  const banner = $("#live-pick-banner");
  if (!state.pickingTarget) {
    banner.classList.add("is-hidden");
    return;
  }
  const { idx, mode } = state.pickingTarget;
  banner.classList.remove("is-hidden");
  banner.textContent =
    mode === "locator"
      ? `ステップ #${String(idx + 1).padStart(2, "0")} のタップ対象を選択中 — 端末画面を直接クリックしてください`
      : `ステップ #${String(idx + 1).padStart(2, "0")} の画面確認テキストを追加中 — 端末画面をクリックしてください`;
}

async function refreshLiveDevice() {
  const btn = $("#btn-live-observe");
  btn.disabled = true;
  btn.textContent = "取得中...";
  try {
    const appParam = state.activeScenario?.app ? `?app=${encodeURIComponent(state.activeScenario.app)}` : "";
    state.liveObs = await api(`/api/device/observe${appParam}`);
    renderLiveStage();
    renderLiveElements();
  } catch (err) {
    toast(`端末画面の取得に失敗: ${err.message}`, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "画面を更新";
  }
}

function renderLiveStage() {
  const stage = $("#live-stage");
  if (!state.liveObs) {
    stage.innerHTML = `<div class="empty-state">「画面を更新」を押すと接続中の端末画面が表示されます。</div>`;
    return;
  }
  const media = state.liveObs.media_type || "image/jpeg";
  const els = state.liveObs.elements || [];
  const { maxW, maxH } = inferScreenSize(els);

  stage.innerHTML = `<img src="data:${media};base64,${state.liveObs.screenshot_b64}" alt="接続端末の画面" /><div id="live-hit-layer" class="phone-overlay-interactive"></div>`;
  const layer = $("#live-hit-layer");
  const caption = $("#live-hover-caption");

  els.forEach((el) => {
    if (!el.frame) return;
    const fw = el.frame.width ?? el.frame.w ?? 0;
    const fh = el.frame.height ?? el.frame.h ?? 0;
    if (fw <= 0 || fh <= 0) return;

    const box = document.createElement("div");
    const denied = isDeniedText(el.text);
    box.className = `hitbox${denied ? " is-denied" : ""}`;
    box.style.left = `${(el.frame.x / maxW) * 100}%`;
    box.style.top = `${(el.frame.y / maxH) * 100}%`;
    box.style.width = `${(fw / maxW) * 100}%`;
    box.style.height = `${(fh / maxH) * 100}%`;
    const clean = (el.text || el.id || el.role || `#${el.index}`).replace(/\s+/g, " ").trim();
    box.title = denied ? `[安全ガード] ${clean}` : clean;

    box.addEventListener("mouseenter", () => {
      caption.textContent = denied ? `⚠ 安全ガード対象: ${clean}` : `[${el.index}] ${clean}`;
    });
    box.addEventListener("mouseleave", () => {
      caption.textContent = "画面上の要素にカーソルを合わせると名前が表示されます";
    });
    box.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (state.liveMode === "pick") applyPickedElement(el);
      else executeLiveAction({ kind: "tap", target: el.index }, el.text);
    });
    layer.appendChild(box);
  });
}

function renderLiveElements() {
  const list = $("#live-elements-list");
  const els = state.liveObs?.elements || [];
  $("#live-el-count").textContent = `(${els.length})`;
  const q = ($("#live-el-filter").value || "").trim().toLowerCase();
  const filtered = els.filter((e) => {
    if (!q) return true;
    return (
      (e.text || "").toLowerCase().includes(q) ||
      (e.id || "").toLowerCase().includes(q) ||
      (e.role || "").toLowerCase().includes(q)
    );
  });

  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state">${els.length ? "一致する要素がありません" : "要素なし"}</div>`;
    return;
  }

  list.innerHTML = filtered
    .map((el) => {
      const denied = isDeniedText(el.text);
      return `<div class="el-row${denied ? " is-denied" : ""}" data-el-idx="${el.index}">
        <div class="el-main">
          <div class="el-text">${el.text ? formatLabelHtml(el.text) : esc(el.id || "(テキストなし)")}</div>
          <div class="el-sub mono">#${el.index} · ${esc(el.role || "")}${denied ? ` · ガード(${esc(denied)})` : ""}</div>
        </div>
        <button class="btn btn-xs ${state.liveMode === "act" ? (denied ? "btn-danger" : "btn-s0") : ""}" data-el-op="go" type="button">
          ${state.liveMode === "pick" ? "選択" : "タップ"}
        </button>
      </div>`;
    })
    .join("");

  list.querySelectorAll("[data-el-op]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.closest("[data-el-idx]").dataset.elIdx);
      const el = els.find((e) => e.index === idx);
      if (!el) return;
      if (state.liveMode === "pick") applyPickedElement(el);
      else executeLiveAction({ kind: "tap", target: el.index }, el.text);
    });
  });
}

function applyPickedElement(el) {
  if (!state.activeScenario) {
    toast("先に左の一覧からシナリオを開いてください。", true);
    return;
  }
  const pick = state.pickingTarget || { idx: state.selectedStepIdx, mode: "locator" };
  if (!state.activeScenario.steps.length) {
    state.activeScenario.steps.push({ action: "tap", intent: "", locator: {} });
    pick.idx = 0;
  }
  const step = state.activeScenario.steps[pick.idx];
  const cleanText = (el.text || "").replace(/\s+/g, " ").trim().slice(0, 60);

  if (pick.mode === "locator") {
    step.action = "tap";
    step.locator = {
      id: el.id || "",
      role: el.role || "",
      text: cleanText,
      selector: el.selector || "",
      frame: el.frame || null,
    };
    toast(`ステップ #${pick.idx + 1} の対象を「${cleanText || el.id}」に設定しました`);
  } else {
    step.expect = step.expect || { app: "", any_text: [], all_text: [], not_text: [] };
    step.expect.any_text = step.expect.any_text || [];
    if (cleanText && !step.expect.any_text.includes(cleanText)) {
      step.expect.any_text.push(cleanText);
    }
    toast(`ステップ #${pick.idx + 1} の画面確認に「${cleanText}」を追加しました`);
  }

  state.pickingTarget = null;
  markDirty(true);
  updatePickBanner();
  renderScenarioHeaderAndSettings();
  renderStoryboard();
  renderStepInspector();
}

async function executeLiveAction(action, label = "") {
  const denied = action.kind === "tap" ? isDeniedText(label) : null;
  let force = false;
  if (denied) {
    const ok = window.confirm(
      `安全ガード: 「${label}」には禁止ワード「${denied}」が含まれています。\n本当に実機でタップしますか？`,
    );
    if (!ok) return;
    force = true;
  }
  const record =
    state.liveMode === "act" && $("#live-record-toggle").checked && state.activeScenarioFile
      ? state.activeScenarioFile
      : null;

  try {
    const res = await api("/api/device/act", {
      method: "POST",
      body: {
        app: state.activeScenario?.app || state.liveObs?.current_app || null,
        action,
        elements: state.liveObs?.elements || [],
        force,
        record_to_scenario: record,
        intent: label || action.kind,
      },
    });
    state.liveObs = {
      ...(state.liveObs || {}),
      current_app: res.current_app,
      screenshot_b64: res.screenshot_b64,
      elements: res.elements,
    };
    renderLiveStage();
    renderLiveElements();
    if (res.recorded && state.activeScenarioFile) {
      toast("操作を実行し、シナリオに追記しました");
      openScenario(state.activeScenarioFile);
    }
  } catch (err) {
    toast(err.message, true);
  }
}

/* ---------------- Missing-ID Report Modal ---------------- */

async function openMissingIdReportModal() {
  if (!state.activeScenarioFile) return;
  $("#modal-report").classList.remove("is-hidden");
  await refreshMissingIdReport();
}

async function refreshMissingIdReport() {
  if (!state.activeScenarioFile) return;
  const weakOnly = $("#report-weak-only").checked;
  const fn = encodeURIComponent(state.activeScenarioFile);
  $("#btn-report-open-html").href = `/api/scenarios/${fn}/missing-ids/export?format=html&weak_only=${weakOnly}`;
  const body = $("#report-modal-body");
  body.innerHTML = `<div class="empty-state">レポートを集計中...</div>`;
  try {
    const rep = await api(`/api/scenarios/${fn}/missing-ids?weak_only=${weakOnly}`);
    $("#report-summary-badges").innerHTML = `
      <span class="badge badge-fail">要対応 ${rep.critical_count}</span>
      <span class="badge badge-s2">推奨 ${rep.recommended_count}</span>
    `;
    if (!rep.items?.length) {
      body.innerHTML = `<div class="empty-state">該当する ID 未設定ステップはありません。</div>`;
      return;
    }
    body.innerHTML = rep.items
      .map((it, idx) => {
        const stepsStr = (it.step_numbers || []).map((n) => `#${String(n).padStart(2, "0")}`).join(", ");
        const sevBadge =
          it.severity === "critical"
            ? `<span class="badge badge-fail">要対応（座標依存）</span>`
            : `<span class="badge badge-s2">推奨（テキスト依存）</span>`;
        const sw = Math.max(1, it.screen_width || 393);
        const sh = Math.max(1, it.screen_height || 852);
        let ov = "";
        if (it.frame && it.frame.width > 0 && it.frame.height > 0) {
          ov = `<div class="tap-box" style="left:${(it.frame.x / sw) * 100}%;top:${(it.frame.y / sh) * 100}%;width:${(it.frame.width / sw) * 100}%;height:${(it.frame.height / sh) * 100}%"></div>`;
        } else if (it.x != null && it.y != null) {
          ov = `<div class="tap-crosshair" style="left:${(it.x / sw) * 100}%;top:${(it.y / sh) * 100}%"></div>`;
        }
        const shot = it.frame_rel_url
          ? `<div class="phone-stage report-shot-stage"><img src="${esc(it.frame_rel_url)}" alt="Step" /><div class="phone-overlay">${ov}</div></div>`
          : `<div class="empty-state report-shot-empty">スクショ未取得</div>`;
        return `<div class="panel-box report-item-card">
          <div>${shot}</div>
          <div>
            <div class="row-top">
              <strong>${idx + 1}. ${esc(it.intent)}</strong>
              <span>${sevBadge} <span class="mono muted">Step ${esc(stepsStr)}</span></span>
            </div>
            <div class="muted text-sm mt-sm">${esc(it.reason)}</div>
            <div class="kv-grid mt-sm mb-0">
              <div class="kv-k">現在の指定</div><div class="kv-v mono">${esc(it.current_locator)}</div>
              <div class="kv-k">推奨 ID 案</div><div class="kv-v"><span class="badge badge-s0 mono">${esc(it.suggested_id)}</span></div>
            </div>
          </div>
        </div>`;
      })
      .join("");
  } catch (err) {
    body.innerHTML = `<div class="empty-state">${esc(err.message)}</div>`;
  }
}

/* ---------------- Compile & New Scenario ---------------- */

async function openCompileModal() {
  if (!state.runs.length) await loadRuns();
  const box = $("#compile-runs-checklist");
  box.innerHTML = state.runs.length
    ? state.runs
        .slice(0, 25)
        .map(
          (r) => `<label class="check-item">
            <input type="checkbox" value="${esc(r.rel_path)}" ${r.succeeded ? "checked" : ""} />
            <span>${esc(r.goal || r.rel_path)}</span>
            ${statusBadge(r.status, r.quality)}
            <span class="muted mono">(${r.steps}歩)</span>
          </label>`,
        )
        .join("")
    : `<div class="empty-state">選択できる実行履歴がありません。</div>`;
  $("#compile-status").textContent = "";
  $("#modal-compile").classList.remove("is-hidden");
}

function openNewScenarioModal() {
  $("#new-sc-name").value = "";
  $("#new-sc-app").value = state.liveObs?.current_app || state.activeScenario?.app || "";
  $("#new-sc-platform").value = state.liveObs?.device?.platform || state.activeScenario?.platform || "";
  $("#modal-new-scenario").classList.remove("is-hidden");
  setTimeout(() => $("#new-sc-name").focus(), 20);
}

export function initScenariosView() {
  $("#btn-toggle-sidebar").addEventListener("click", () => {
    state.sidebarAutoCollapsed = false;
    setSidebarCollapsed(!state.sidebarCollapsed);
  });
  $("#scenario-search").addEventListener("input", (e) => {
    state.scenarioQuery = e.target.value;
    renderScenarioList();
  });
  $("#btn-clear-live-badges").addEventListener("click", () => {
    state.liveReplayScenario = null;
    state.liveReplaySteps = {};
    renderStoryboard();
  });
  $("#btn-undo-step").addEventListener("click", () => undoLastChange());
  $("#btn-toggle-device").addEventListener("click", () => toggleDevicePanel());
  $("#btn-open-device-from-edit").addEventListener("click", () => toggleDevicePanel(true));
  $("#btn-close-device").addEventListener("click", () => toggleDevicePanel(false));

  $("#btn-toggle-settings").addEventListener("click", () => {
    $("#sc-settings-drawer").classList.toggle("is-hidden");
  });
  $("#sc-meta-name").addEventListener("input", (e) => {
    if (!state.activeScenario) return;
    state.activeScenario.name = e.target.value;
    $("#sc-title").textContent = e.target.value || state.activeScenarioFile;
    markDirty(true);
  });
  $("#sc-meta-app").addEventListener("input", (e) => {
    if (!state.activeScenario) return;
    state.activeScenario.app = e.target.value || "";
    markDirty(true);
    renderScenarioHeaderAndSettings();
  });
  $("#sc-meta-platform").addEventListener("input", (e) => {
    if (!state.activeScenario) return;
    state.activeScenario.platform = e.target.value || "";
    markDirty(true);
    renderScenarioHeaderAndSettings();
  });
  $("#edit-source").addEventListener("click", () => {
    if (!state.activeScenarioFile) return;
    if (state.dirty && state.scenarioSource) return toast("Save your changes first.", true);
    $("#source-content").value = state.scenarioSource || JSON.stringify({ name: state.activeScenario.name, steps: [] }, null, 2);
    $("#source-error").textContent = "";
    $("#source-dialog").showModal();
  });
  $("#source-save").addEventListener("click", async () => {
    const filename = state.activeScenarioFile;
    try {
      await api(`/api/scenarios/${encodeURIComponent(filename)}/source`, {
        method: "PUT", body: { raw: $("#source-content").value },
      });
      $("#source-dialog").close();
      await loadScenarios(filename);
    } catch (err) {
      $("#source-error").textContent = err.message;
    }
  });
  $("#sc-meta-vars").addEventListener("input", (e) => {
    if (!state.activeScenario) return;
    const vars = {};
    e.target.value.split("\n").forEach((line) => {
      const idx = line.indexOf("=");
      if (idx > 0) vars[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    });
    state.activeScenario.vars = vars;
    markDirty(true);
  });

  $("#btn-insert-step").addEventListener("click", () => {
    if (!state.activeScenario) return;
    pushUndo();
    const insertAt = state.activeScenario.steps.length ? state.selectedStepIdx + 1 : 0;
    state.activeScenario.steps.splice(insertAt, 0, { action: "tap", intent: "", locator: { text: "" } });
    state.selectedStepIdx = insertAt;
    markDirty(true);
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
  });

  $("#btn-save-scenario").addEventListener("click", saveActiveScenario);
  $("#btn-replay-scenario").addEventListener("click", replayActiveScenario);
  $("#btn-open-report").addEventListener("click", openMissingIdReportModal);
  $("#btn-close-report").addEventListener("click", () => $("#modal-report").classList.add("is-hidden"));
  $("#report-weak-only").addEventListener("change", refreshMissingIdReport);
  $("#btn-report-copy-md").addEventListener("click", async () => {
    if (!state.activeScenarioFile) return;
    const weakOnly = $("#report-weak-only").checked;
    const fn = encodeURIComponent(state.activeScenarioFile);
    try {
      const resp = await fetch(`/api/scenarios/${fn}/missing-ids/export?format=md&weak_only=${weakOnly}`);
      const md = await resp.text();
      await navigator.clipboard.writeText(md);
      toast("Markdown レポートをクリップボードにコピーしました");
    } catch (err) {
      toast(`コピーに失敗: ${err.message}`, true);
    }
  });
  $("#btn-new-scenario").addEventListener("click", openNewScenarioModal);
  $("#btn-close-new-sc").addEventListener("click", () => $("#modal-new-scenario").classList.add("is-hidden"));
  $("#form-new-scenario").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const name = String(fd.get("name") || "").trim();
    if (!name) return;
    const safe = name.replace(/[^a-zA-Z0-9_-]/g, "_") || "new_scenario";
    state.activeScenarioFile = `${safe}.yaml`;
    state.activeScenario = {
      name,
      app: String(fd.get("app") || "").trim(),
      platform: String(fd.get("platform") || "").trim(),
      strict_locators: false,
      vars: {},
      steps: [],
    };
    state.activeScenarioLint = null;
    state.undoStack = [];
    updateUndoButton();
    $("#modal-new-scenario").classList.add("is-hidden");
    renderScenarioHeaderAndSettings();
    renderStoryboard();
    renderStepInspector();
    state.scenarioSource = "";
    markDirty(true);
  });
  $("#btn-open-compile").addEventListener("click", openCompileModal);
  $("#btn-close-compile").addEventListener("click", () => $("#modal-compile").classList.add("is-hidden"));

  $("#form-compile").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const runPaths = $$("#compile-runs-checklist input:checked").map((c) => c.value);
    if (!runPaths.length) {
      toast("元にする履歴を 1 つ以上選んでください。", true);
      return;
    }
    try {
      const res = await api("/api/scenarios/compile", {
        method: "POST",
        body: { name: fd.get("name"), app: fd.get("app") || null, run_paths: runPaths },
      });
      $("#modal-compile").classList.add("is-hidden");
      toast(`${res.file} を生成しました（${res.steps} ステップ）`);
      await loadScenarios();
      openScenario(res.file);
    } catch (err) {
      $("#compile-status").textContent = err.message;
    }
  });

  $("#btn-live-observe").addEventListener("click", refreshLiveDevice);
  $("#live-el-filter").addEventListener("input", renderLiveElements);
  $$("[data-live-mode]").forEach((b) => b.addEventListener("click", () => setLiveMode(b.dataset.liveMode)));
  $$("[data-quick-action]").forEach((b) =>
    b.addEventListener("click", () => executeLiveAction({ kind: b.dataset.quickAction }, b.dataset.quickAction)),
  );
}
