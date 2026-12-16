/* View 3: Heal & Review Queue */

import {
  $,
  $$,
  ACTION_META,
  api,
  describeScenarioStep,
  esc,
  sourceBadge,
  state,
  toast,
} from "../core.js";

let _onJumpToRun = null;

export function setJumpToRunHandler(fn) {
  _onJumpToRun = fn;
}

const REVIEW_LABEL = {
  pending: "未確認",
  approved: "学習承認",
  patched: "反映済",
  ignored: "無視",
};

export async function loadHeals() {
  try {
    state.heals = await api("/api/heals");
    const pendingCount = state.heals.filter((h) => h.review_status === "pending").length;
    const badge = $("#nav-heal-badge");
    badge.textContent = String(pendingCount);
    badge.classList.toggle("is-hidden", pendingCount === 0);
    renderHealsList();
    renderHealDetail();
  } catch (err) {
    toast(`修復レビューの取得に失敗: ${err.message}`, true);
  }
}

function renderHealsList() {
  const list = $("#heals-list");
  const filtered = state.heals.filter((h) => {
    if (state.healFilter === "all") return true;
    return h.review_status === state.healFilter;
  });
  if (!filtered.length) {
    list.innerHTML = `<div class="empty-state">該当する項目はありません。</div>`;
    return;
  }
  list.innerHTML = filtered
    .map((h) => {
      const sel = h.key === state.activeHealKey ? " is-selected" : "";
      return `<div class="list-row${sel}" data-heal-key="${esc(h.key)}">
        <div class="row-top">
          <span class="row-title">${esc(h.goal || h.run_id)}</span>
          <span class="badge badge-neutral">${esc(REVIEW_LABEL[h.review_status] || h.review_status)}</span>
        </div>
        <div class="row-meta">
          ${sourceBadge(h.source)}
          <span>Step #${h.step}</span>
          <span>${esc(h.escalation_reason || "大型AIによる判断")}</span>
        </div>
      </div>`;
    })
    .join("");

  list.querySelectorAll("[data-heal-key]").forEach((row) => {
    row.addEventListener("click", () => {
      state.activeHealKey = row.dataset.healKey;
      renderHealsList();
      renderHealDetail();
    });
  });
}

async function populateHealStepSelect(filename) {
  const stepSel = $("#heal-patch-idx");
  if (!stepSel || !filename) return;
  if (!state.scenarioCache[filename]) {
    try {
      const data = await api(`/api/scenarios/${encodeURIComponent(filename)}`);
      state.scenarioCache[filename] = data.scenario;
    } catch {
      return;
    }
  }
  const steps = state.scenarioCache[filename]?.steps || [];
  stepSel.innerHTML = steps
    .map(
      (st, i) =>
        `<option value="${i}">#${String(i + 1).padStart(2, "0")} [${ACTION_META[st.action]?.label || st.action}] ${esc(describeScenarioStep(st))}</option>`,
    )
    .join("");
}

function renderHealDetail() {
  const item = state.heals.find((h) => h.key === state.activeHealKey);
  const body = $("#heal-detail-body");
  if (!item) {
    $("#heal-detail-title").textContent = "レビュー詳細";
    $("#heal-detail-key").textContent = "";
    body.innerHTML = `<div class="empty-state">左の一覧から項目を選択してください。</div>`;
    return;
  }

  $("#heal-detail-title").textContent = item.goal || item.run_id;
  $("#heal-detail-key").textContent = `Step #${item.step}`;

  const scList = state.scenarios.filter((s) => !s.error);
  const scOptions = scList
    .map((s) => `<option value="${esc(s.file)}">${esc(s.name || s.file)} (${s.step_count} ステップ)</option>`)
    .join("");

  body.innerHTML = `
    <div class="heal-detail-grid">
      <div class="phone-stage">
        <img src="${esc(item.frame_url)}" alt="修復時の画面" />
      </div>
      <div>
        <div class="summary-callout">
          <div class="row-top">
            <div class="summary-callout-title">${esc(item.goal || "ステップ修復")}</div>
            <button class="btn btn-xs" id="btn-heal-open-run" type="button">実行履歴で前後を見る →</button>
          </div>
          <div class="row-meta">
            ${sourceBadge(item.source)}
            <span class="badge badge-neutral">${esc(REVIEW_LABEL[item.review_status] || item.review_status)}</span>
          </div>
        </div>

        <div class="kv-grid">
          <div class="kv-k">起きた理由</div><div class="kv-v"><span class="badge badge-s2">${esc(item.escalation_reason || "大型AIによる判断")}</span></div>
          <div class="kv-k">実行した操作</div><div class="kv-v mono">${esc(item.action?.kind || "")}${item.action?.target != null ? ` [#${item.action.target}]` : ""}</div>
          <div class="kv-k">アプリ</div><div class="kv-v mono">${esc(item.current_app || "-")}</div>
          <div class="kv-k">実行ID</div><div class="kv-v mono muted">${esc(item.run_id)}</div>
        </div>

        <div class="heal-actions-box">
          <strong>次のアクションを選ぶ</strong>
          <div class="pane-actions">
            <button class="btn btn-s1" id="btn-heal-approve" type="button">学習データとして承認</button>
            <button class="btn" id="btn-heal-ignore" type="button">今回は無視</button>
          </div>

          <div id="locator-repair" ${item.escalation_reason === "replay_recovery" ? "hidden" : ""}>
          <div class="section-label" style="margin-top:4px">または、既存シナリオの要素をこの画面で更新する</div>
          <div class="form-stack">
            <div class="form-row">
              <label>対象シナリオ</label>
              <select class="input" id="heal-patch-sc">${scOptions || `<option value="">シナリオがありません</option>`}</select>
            </div>
            <div class="form-row">
              <label>更新するステップ</label>
              <select class="input" id="heal-patch-idx"><option value="0">読み込み中...</option></select>
            </div>
            <div>
              <button class="btn btn-s0" id="btn-heal-patch" type="button" ${scOptions ? "" : "disabled"}>シナリオに反映する</button>
            </div>
          </div>
          </div>
        </div>
      </div>
    </div>
  `;

  if (scList.length && item.escalation_reason !== "replay_recovery") {
    populateHealStepSelect(scList[0].file);
    $("#heal-patch-sc").addEventListener("change", (e) => populateHealStepSelect(e.target.value));
  }

  $("#btn-heal-open-run").addEventListener("click", () => {
    if (_onJumpToRun) _onJumpToRun(item.run_rel, item.step);
  });
  $("#btn-heal-approve").addEventListener("click", () => submitHealDecision(item.key, "approved"));
  $("#btn-heal-ignore").addEventListener("click", () => submitHealDecision(item.key, "ignored"));
  $("#btn-heal-patch").addEventListener("click", () => {
    const scenarioName = $("#heal-patch-sc").value;
    const stepIndex = Number($("#heal-patch-idx").value || 0);
    submitHealDecision(item.key, "patched", scenarioName, stepIndex);
  });
}

async function submitHealDecision(key, decision, scenarioName = null, stepIndex = null) {
  try {
    const res = await api("/api/heals/action", {
      method: "POST",
      body: { key, decision, scenario_name: scenarioName, step_index: stepIndex },
    });
    toast(res.patched ? `${res.patched} に反映しました` : `「${REVIEW_LABEL[decision] || decision}」に更新しました`);
    await loadHeals();
  } catch (err) {
    toast(err.message, true);
  }
}

export function initHealsView() {
  $("#btn-refresh-heals").addEventListener("click", loadHeals);
  $$("[data-heal-filter]").forEach((b) => {
    b.addEventListener("click", () => {
      state.healFilter = b.dataset.healFilter;
      $$("[data-heal-filter]").forEach((x) => x.classList.toggle("is-active", x === b));
      renderHealsList();
    });
  });
}
