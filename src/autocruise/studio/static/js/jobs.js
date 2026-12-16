/* Service health polling & background job drawer */

import { $, api, esc, state, toast } from "./core.js";

let _onJobDone = null;
let _onJobUpdate = null;
let _onOpenRun = null;
let _lastCompletedRunId = null;

export function setJobDoneHandler(fn) {
  _onJobDone = fn;
}

export function setJobUpdateHandler(fn) {
  _onJobUpdate = fn;
}

export function setJobOpenRunHandler(fn) {
  _onOpenRun = fn;
}

export async function pollStatus() {
  try {
    const st = await api("/api/status");
    state.status = st;

    const reinDot = $("#status-rein .dot");
    reinDot.className = `dot ${st.rein.ok ? "dot-ok" : "dot-off"}`;
    const devs = st.rein.devices || [];
    $("#status-rein-detail").textContent = st.rein.ok
      ? devs.length ? `${devs[0].platform?.toUpperCase() || "端末"} 接続中` : "端末なし"
      : "未接続";

    const weighDot = $("#status-weigh .dot");
    weighDot.className = `dot ${st.weigh.ok ? "dot-ok" : "dot-off"}`;
    $("#status-weigh-detail").textContent = st.weigh.ok
      ? (st.weigh.models && st.weigh.models[0]) || "待機中"
      : "停止中";

    const safety = $("#safety-chip");
    if (safety && st.deny_words?.length) {
      safety.title = `誤操作防止ワード: ${st.deny_words.join(" / ")}`;
    }

    const running = st.active_job && st.active_job.status === "running";
    $("#btn-abort").classList.toggle("is-hidden", !running);
    $("#btn-job-drawer").classList.toggle("is-hidden", !running && !state.trackedJobId);
    if (running) {
      $("#job-pill-label").textContent = `${st.active_job.label} 実行中`;
      if (!state.trackedJobId) trackJob(st.active_job.job_id);
    }
  } catch {
    // ignore transient error
  }
}

export async function requestAbort() {
  try {
    const res = await api("/api/abort", { method: "POST" });
    toast(res.aborted ? "緊急停止を送信しました。" : "実行中のジョブはありません。");
  } catch (err) {
    toast(err.message, true);
  }
}

export function trackJob(jobId) {
  state.trackedJobId = jobId;
  $("#job-drawer").classList.remove("is-hidden");
  $("#btn-job-drawer").classList.remove("is-hidden");
  if (state.jobPollTimer) clearInterval(state.jobPollTimer);

  const poll = async () => {
    try {
      const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
      $("#job-drawer-title").textContent = `${job.kind === "replay" ? "シナリオ再生" : "モデル学習"}: ${job.label}`;
      const rejected = job.result?.quality?.passed === false;
      const ok = job.status === "done" && job.result?.succeeded !== false && !rejected;
      const verdict = job.result?.status || job.status;
      const summary = rejected ? `${verdict} · 品質基準未達` : verdict;
      $("#job-drawer-status").textContent = summary;
      const dot = $("#job-drawer-dot");
      dot.className = `dot ${job.status === "running" ? "dot-run" : ok ? "dot-ok" : "dot-err"}`;
      $("#btn-job-drawer-abort").classList.toggle("is-hidden", job.status !== "running");
      const logsEl = $("#job-drawer-logs");
      logsEl.textContent = (job.logs || []).join("\n") || "起動中...";
      logsEl.scrollTop = logsEl.scrollHeight;

      if (job.kind === "replay" && job.scenario_file) {
        state.liveReplayScenario = job.scenario_file;
        state.liveReplaySteps = job.step_states || {};
      }
      if (_onJobUpdate) _onJobUpdate(job);

      if (job.status !== "running") {
        clearInterval(state.jobPollTimer);
        state.jobPollTimer = null;
        pollStatus();
        if (_onJobDone) _onJobDone(job);
        const runId = job.kind === "replay" && job.result?.trace_path ? job.result.run_id : null;
        _lastCompletedRunId = runId || null;
        $("#btn-job-open-run").classList.toggle("is-hidden", !runId);
        const action =
          runId && _onOpenRun
            ? { label: "実行結果を見る →", onClick: () => _onOpenRun(runId) }
            : null;
        toast(
          `${job.label}: ${summary}`,
          !ok,
          action,
        );
      } else {
        $("#btn-job-open-run").classList.add("is-hidden");
      }
    } catch {
      clearInterval(state.jobPollTimer);
      state.jobPollTimer = null;
    }
  };
  poll();
  state.jobPollTimer = setInterval(poll, 1000);
}

function renderStatusPopover(kind) {
  const pop = $("#status-popover");
  const st = state.status;
  if (!st) return;
  const isRein = kind === "rein";
  const info = isRein ? st.rein : st.weigh;
  const title = isRein ? "実機操作サーバー (rein)" : "ローカル高速AIサーバー (weigh)";
  const cmd = isRein
    ? "./bin/rein serve -addr 127.0.0.1:7200"
    : /^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(info.configured_model)
      ? `uv run weigh serve --model ${info.configured_model} --port 8000`
      : "uv run weigh serve --port 8000";
  const detail = isRein
    ? info.ok
      ? `接続端末: ${(info.devices || []).map((d) => `${d.platform} (${d.serial})`).join(", ") || "なし"}`
      : "未接続です。USB接続した端末を用意し、下記コマンドで rein を起動してください。"
    : info.ok
      ? `ロード済みモデル: ${(info.models || []).join(", ") || "なし"}`
      : "停止中です。高速AI (S1) を使う場合は下記コマンドで weigh を起動してください。";

  pop.dataset.kind = kind;
  pop.innerHTML = `
    <div class="row-top">
      <strong>${esc(title)}</strong>
      <span class="badge ${info.ok ? "badge-pass" : "badge-neutral"}">${info.ok ? "稼働中" : "停止中"}</span>
    </div>
    <div class="muted text-sm">接続先: <span class="mono">${esc(info.url || "-")}</span></div>
    <div class="text-sm">${esc(detail)}</div>
    <pre class="cmd-box mono">${esc(cmd)}</pre>
    <div class="pane-actions">
      <button class="btn btn-xs" id="btn-copy-svc-cmd" type="button">起動コマンドをコピー</button>
      <button class="btn btn-xs" id="btn-close-status-pop" type="button">閉じる</button>
    </div>
  `;
  pop.classList.remove("is-hidden");
  $("#btn-copy-svc-cmd").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(cmd);
      toast("起動コマンドをコピーしました");
    } catch {
      toast("コピーに失敗しました", true);
    }
  });
  $("#btn-close-status-pop").addEventListener("click", () => pop.classList.add("is-hidden"));
}

export function initJobControls() {
  $("#btn-abort").addEventListener("click", requestAbort);
  $("#btn-job-drawer-abort").addEventListener("click", requestAbort);
  $("#btn-job-drawer").addEventListener("click", () => $("#job-drawer").classList.toggle("is-hidden"));
  $("#btn-job-drawer-close").addEventListener("click", () => $("#job-drawer").classList.add("is-hidden"));
  $("#btn-job-open-run").addEventListener("click", () => {
    if (_lastCompletedRunId && _onOpenRun) {
      $("#job-drawer").classList.add("is-hidden");
      _onOpenRun(_lastCompletedRunId);
    }
  });

  const togglePop = (kind) => {
    const pop = $("#status-popover");
    if (!pop.classList.contains("is-hidden") && pop.dataset.kind === kind) {
      pop.classList.add("is-hidden");
    } else {
      renderStatusPopover(kind);
    }
  };
  $("#status-rein").addEventListener("click", () => togglePop("rein"));
  $("#status-weigh").addEventListener("click", () => togglePop("weigh"));
}
