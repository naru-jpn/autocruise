/* Shared Studio state, DOM/API utilities, and human-readable formatters */

export const state = {
  view: "scenarios",
  status: null,
  scenarios: [],
  scenarioCache: {},
  activeScenarioFile: null,
  activeScenario: null,
  activeScenarioLint: null,
  selectedStepIdx: 0,
  dirty: false,
  undoStack: [],
  sidebarCollapsed: false,
  sidebarAutoCollapsed: false,
  devicePanelOpen: false,
  liveReplayScenario: null,
  liveReplaySteps: {},
  pickingTarget: null,
  liveMode: "pick",
  liveObs: null,
  scenarioQuery: "",
  runs: [],
  runFilter: "all",
  runQuery: "",
  activeRunRel: null,
  activeRunMeta: null,
  activeRunSteps: [],
  activeStepIdx: 0,
  heals: [],
  healFilter: "pending",
  activeHealKey: null,
  flywheel: null,
  trackedJobId: null,
  jobPollTimer: null,
};

export const $ = (sel) => document.querySelector(sel);
export const $$ = (sel) => Array.from(document.querySelectorAll(sel));

export function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function toast(msg, isError = false, action = null) {
  const el = document.createElement("div");
  el.className = `toast${isError ? " toast-err" : ""}`;
  const span = document.createElement("span");
  span.textContent = msg;
  el.appendChild(span);
  if (action && action.label && action.onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-action";
    btn.textContent = action.label;
    btn.addEventListener("click", () => {
      action.onClick();
      el.remove();
    });
    el.appendChild(btn);
  }
  $("#toast-container").appendChild(el);
  setTimeout(() => el.remove(), action ? 6000 : 3400);
}

export async function api(path, opts = {}) {
  const init = {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  };
  if (init.body && typeof init.body !== "string") {
    init.body = JSON.stringify(init.body);
  }
  const resp = await fetch(path, init);
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const data = await resp.json();
      if (data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return resp.json();
}

export const ACTION_META = {
  tap: { label: "タップ", cls: "act-tap" },
  tap_xy: { label: "座標タップ", cls: "act-tap" },
  assert: { label: "画面確認", cls: "act-assert" },
  wait_for: { label: "表示待ち", cls: "act-assert" },
  ai_assert: { label: "AI視覚確認", cls: "act-other" },
  scroll_down: { label: "下スクロール", cls: "act-scroll" },
  scroll_up: { label: "上スクロール", cls: "act-scroll" },
  back: { label: "戻る", cls: "act-other" },
  type: { label: "テキスト入力", cls: "act-other" },
  done: { label: "完了", cls: "act-tap" },
};

export function actionPill(kind) {
  const m = ACTION_META[kind] || { label: kind || "操作", cls: "act-other" };
  return `<span class="act-pill ${m.cls}">${esc(m.label)}</span>`;
}

export function statusBadge(status, quality) {
  const badges = {
    passed: ["pass", "成功"],
    recovered: ["healed", "復旧後に成功"],
    failed: ["fail", "失敗"],
  };
  const [style, label] = badges[status] || badges.failed;
  const gate = quality?.passed === false
    ? ` <span class="badge badge-fail" title="${esc(quality.violations.join(", "))}">品質基準未達</span>`
    : "";
  return `<span class="badge badge-${style}">${label}</span>${gate}`;
}

export function sourceBadge(src) {
  const s = (src || "s1").toLowerCase();
  if (s === "s0") return `<span class="badge badge-s0">S0 再生</span>`;
  if (s === "s2") return `<span class="badge badge-s2">S2 大型AI</span>`;
  return `<span class="badge badge-s1">S1 高速AI</span>`;
}

export function tierBarHtml(s0, s1, s2) {
  const total = Math.max(1, (s0 || 0) + (s1 || 0) + (s2 || 0));
  return `<div class="tier-bar" title="S0再生:${s0} / S1高速AI:${s1} / S2大型AI:${s2}">
    <div class="tier-seg-s0" style="width:${((s0 || 0) / total) * 100}%"></div>
    <div class="tier-seg-s1" style="width:${((s1 || 0) / total) * 100}%"></div>
    <div class="tier-seg-s2" style="width:${((s2 || 0) / total) * 100}%"></div>
  </div>`;
}

const RESOURCE_LABEL_RE = /^(?:ic|icon|img|btn|tab|nav|bg)_[A-Za-z0-9_]+$|^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/;

export function isResourceLabel(text) {
  return RESOURCE_LABEL_RE.test(String(text || "").trim());
}

export function formatLabelHtml(text) {
  const s = String(text || "");
  if (isResourceLabel(s)) {
    return `<span class="badge badge-icon" title="画面文字ではなく画像アセット名（アクセシビリティラベル）です">アイコン</span> <span class="mono">${esc(s)}</span>`;
  }
  return esc(s);
}

export function formatStopReason(reason) {
  const r = String(reason || "").trim();
  if (!r || r === "done" || r === "done_via_heal") return "";
  if (r.includes("strict_locators_blocked_tap_xy")) {
    return "strict_locators により座標依存ステップ（tap_xy）の実行をブロックしました";
  }
  if (r.startsWith("app_crashed(")) {
    return `アプリがクラッシュまたはホーム画面へ離脱しました（${r}）`;
  }
  if (r.startsWith("wait_for_timeout(")) {
    return `待機タイムアウト：期待した画面が表示されませんでした（${r}）`;
  }
  if (r.startsWith("ai_assert_failed:")) {
    return `AI視覚検証に失敗: ${r.slice("ai_assert_failed:".length)}`;
  }
  if (r === "ai_assert_requires_system2") {
    return "AI視覚検証には System 2 (VLM) の設定が必要です";
  }
  if (r.includes("blank_screen_detected")) {
    return "真っ白・真っ黒の空白画面を検出しました（レンダリング異常）";
  }
  if (r.includes("layout_overlap")) {
    return `レイアウト重なり異常を検出しました（${r}）`;
  }
  if (r === "max_steps") return "上限ステップ数に到達（ゴール未達成）";
  if (r === "escalated") return "高速AI (S1) が確信を持てず停止（大型AIフォールバック無効）";
  if (r.includes("stuck")) return "画面が変化せずスタック検知で停止";
  if (r.includes("aborted")) return "ユーザーにより緊急停止";
  if (r.includes("max_heal") || r.includes("heal_budget")) return "自動修復の上限回数に到達";
  if (r.startsWith("false_done_failed_expect:")) {
    const detail = r.slice("false_done_failed_expect:".length);
    const mNone = detail.match(/^none_of_expected_texts_found\((.*)\)$/);
    if (mNone) return `期待した画面に到達できず（${mNone[1]} が見つかりません）`;
    const mMiss = detail.match(/^missing_required_text\((.*)\)$/);
    if (mMiss) return `必須要素が見つからず失敗（${mMiss[1]}）`;
    const mApp = detail.match(/^app_mismatch\((.*)\)$/);
    if (mApp) return `想定外のアプリに遷移して失敗（${mApp[1]}）`;
    const mForb = detail.match(/^forbidden_text_present\((.*)\)$/);
    if (mForb) return `禁止テキストを検出して失敗（${mForb[1]}）`;
    return `完了後の画面確認に失敗（${detail}）`;
  }
  if (r.startsWith("replay_failed") || r.includes("locator")) {
    return `操作対象の要素が見つからず停止（${r}）`;
  }
  return r;
}

export function describeScenarioStep(st) {
  if (!st) return "";
  if (st.action === "tap") {
    const t = st.locator?.text || st.locator?.id || st.locator?.role || "（未指定）";
    return `「${t}」`;
  }
  if (st.action === "tap_xy") return `(${st.x ?? "?"}, ${st.y ?? "?"})`;
  if (st.condition) return JSON.stringify(st.condition);
  if (st.secret) return "Secret input";
  if (st.action === "include") return st.include;
  if (st.action === "type") return `「${st.text || ""}」を入力`;
  if (st.action === "ai_assert") return st.prompt || st.intent || "視覚検証（未記入）";
  if (st.action === "assert" || st.action === "wait_for") {
    const exp = st.expect || {};
    const words = [...(exp.all_id || []), ...(exp.any_id || []), ...(exp.all_text || []), ...(exp.any_text || [])];
    const suffix = st.action === "wait_for" ? `（最大${st.timeout_sec ?? 5}秒）` : "";
    if (words.length) return `${words.slice(0, 3).join(" / ")}${words.length > 3 ? " …" : ""}${suffix}`;
    return exp.app ? `アプリ: ${exp.app}${suffix}` : "画面条件（未設定）";
  }
  return ACTION_META[st.action]?.label || st.action;
}

export function describeScenarioStepHtml(st) {
  if (!st) return "";
  if (st.action === "tap") {
    const t = st.locator?.text || st.locator?.id || st.locator?.role || "（未指定）";
    return isResourceLabel(t) ? formatLabelHtml(t) : `「${esc(t)}」`;
  }
  if (st.action === "assert") {
    const exp = st.expect || {};
    const words = [...(exp.all_text || []), ...(exp.any_text || [])];
    if (words.length) {
      return (
        words
          .slice(0, 3)
          .map((w) => formatLabelHtml(w))
          .join(" / ") + (words.length > 3 ? " …" : "")
      );
    }
    return esc(exp.app ? `アプリ: ${exp.app}` : "画面条件（未設定）");
  }
  return esc(describeScenarioStep(st));
}

export function describeTraceAction(st) {
  const act = st?.decision?.action;
  if (!act) return "";
  if (act.kind === "tap" && act.target != null) {
    const el = (st.elements || []).find((e) => e.index === act.target) || (st.elements || [])[act.target];
    const txt = el?.text ? el.text.replace(/\s+/g, " ").trim().slice(0, 26) : `#${act.target}`;
    return `「${txt}」をタップ`;
  }
  if (act.kind === "tap_xy") return `座標 (${act.x}, ${act.y}) をタップ`;
  if (act.kind === "type") return `「${(act.text || "").slice(0, 20)}」を入力`;
  if (act.kind === "done") return "ゴール達成で終了";
  return ACTION_META[act.kind]?.label || act.kind;
}

export function inferScreenSize(els) {
  let maxW = 393;
  let maxH = 852;
  (els || []).forEach((e) => {
    if (e.frame) {
      const fw = e.frame.width ?? e.frame.w ?? 0;
      const fh = e.frame.height ?? e.frame.h ?? 0;
      maxW = Math.max(maxW, (e.frame.x || 0) + fw);
      maxH = Math.max(maxH, (e.frame.y || 0) + fh);
    }
  });
  return { maxW, maxH };
}

export function isDeniedText(txt) {
  const words = state.status?.deny_words || [];
  return words.find((w) => w && (txt || "").includes(w)) || null;
}

export function formatTime(mtime) {
  if (!mtime) return "-";
  const d = new Date(mtime * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${mm}/${dd} ${hh}:${mi}`;
}

export function preserveScroll(el, renderFn) {
  if (!el) {
    renderFn();
    return;
  }
  const top = el.scrollTop;
  renderFn();
  el.scrollTop = top;
}

export function confirmDiscardIfDirty() {
  if (!state.dirty) return true;
  return window.confirm("未保存の変更があります。破棄して移動しますか？");
}

export function stepLintInfo(st, idx) {
  // Prefer backend-computed lint when scenario has not been modified locally
  const serverStep = !state.dirty ? state.activeScenarioLint?.steps?.[idx] : null;
  if (serverStep) {
    const label =
      serverStep.code === "id"
        ? "ID"
        : serverStep.code === "tap_xy_canvas"
          ? "Canvas"
          : serverStep.code === "tap_xy_fragile"
            ? "座標依存"
            : serverStep.health === "weak"
              ? "要改善"
              : "";
    return { health: serverStep.health, label, message: serverStep.message || "" };
  }
  if (!st) return { health: "strong", label: "", message: "" };
  if (st.action === "tap") {
    const loc = st.locator || {};
    if ((loc.id || "").trim()) return { health: "strong", label: "ID", message: "" };
    if ((loc.text || "").trim() || (loc.selector || "").trim()) {
      return { health: "medium", label: "", message: "" };
    }
    return {
      health: "weak",
      label: "要改善",
      message: "タップ対象の ID・テキストが未設定のため座標依存になっています。",
    };
  }
  if (st.action === "tap_xy") {
    if (st.tap_xy_reason === "canvas") return { health: "medium", label: "Canvas", message: "" };
    return {
      health: "weak",
      label: "座標依存",
      message: "UIボタンへの座標指定は機種差で壊れやすいため、アプリ側に accessibilityIdentifier (id) の付与を推奨します。",
    };
  }
  return { health: "strong", label: "", message: "" };
}
