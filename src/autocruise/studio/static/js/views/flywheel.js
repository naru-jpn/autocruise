/* View 4: Distillation Flywheel Console */

import { $, api, esc, state, tierBarHtml, toast } from "../core.js";
import { pollStatus, trackJob } from "../jobs.js";

export async function loadFlywheel() {
  try {
    const fw = await api("/api/flywheel");
    state.flywheel = fw;
    renderFlywheel(fw);
  } catch (err) {
    toast(`フライホイール情報の取得に失敗: ${err.message}`, true);
  }
}

function renderFlywheel(fw) {
  const recent = fw.recent_runs || [];
  const totS0 = recent.reduce((a, r) => a + (r.s0_steps || 0), 0);
  const totS1 = recent.reduce((a, r) => a + (r.s1_steps || 0), 0);
  const totS2 = recent.reduce((a, r) => a + (r.s2_steps || 0), 0);
  const totAll = Math.max(1, totS0 + totS1 + totS2);
  const localRatio = (((totS0 + totS1) / totAll) * 100).toFixed(1);

  $("#flywheel-metrics").innerHTML = `
    <div class="metric-card">
      <div class="metric-label">総実行回数</div>
      <div class="metric-value">${fw.runs_total}</div>
    </div>
    <div class="metric-card">
      <div class="metric-label">ローカル自律率 (S0+S1)</div>
      <div class="metric-value" style="color:var(--s0)">${localRatio}%</div>
    </div>
    <div class="metric-card">
      <div class="metric-label">承認済み修復</div>
      <div class="metric-value" style="color:var(--s1)">${fw.approved_heals}</div>
    </div>
    <div class="metric-card">
      <div class="metric-label">ローカルモデル数</div>
      <div class="metric-value">${(fw.local_weigh_models || []).length}</div>
    </div>
  `;

  $("#flywheel-runs-chart").innerHTML = recent.length
    ? recent
        .slice(0, 10)
        .map(
          (r) => `<div class="chart-row">
            <span class="chart-label" title="${esc(r.goal || r.run_id)}">${esc(r.goal || r.run_id)}</span>
            ${tierBarHtml(r.s0_steps, r.s1_steps, r.s2_steps)}
            <span class="mono muted" style="text-align:right">${r.s0_steps} / ${r.s1_steps} / ${r.s2_steps}</span>
          </div>`,
        )
        .join("")
    : `<div class="empty-state">まだ実行履歴がありません。</div>`;

  const labelNames = {
    tap: "タップ",
    done: "完了",
    scroll: "スクロール",
    back: "戻る",
    escalate: "エスカレーション",
  };
  const labels = fw.label_counts || {};
  const maxLabel = Math.max(1, ...Object.values(labels));
  $("#flywheel-labels-chart").innerHTML = Object.entries(labels)
    .map(
      ([k, v]) => `<div class="chart-row">
        <span>${esc(labelNames[k] || k)}</span>
        <div class="prob-track"><div class="prob-fill ${k === "done" ? "prob-fill-s0" : k === "escalate" ? "prob-fill-s2" : ""}" style="width:${Math.round((v / maxLabel) * 100)}%"></div></div>
        <span class="mono muted" style="text-align:right">${v} 件</span>
      </div>`,
    )
    .join("");

  $("#flywheel-weigh-dir-badge").textContent = fw.weigh_dir_configured
    ? "weigh リポジトリ連携済み"
    : "学習を実行するには --weigh-dir を指定して起動してください";
  $("#btn-start-train").disabled = !fw.weigh_dir_configured;

  const flakyRows = fw.flakiness || [];
  const flakyEl = $("#flywheel-flakiness-table");
  if (flakyEl) {
    flakyEl.innerHTML = flakyRows.length
      ? `<table class="data-table">
          <thead><tr><th>シナリオ / 目的</th><th>実行数</th><th>成功率</th><th>自動修復率</th><th>状態</th></tr></thead>
          <tbody>
            ${flakyRows
              .slice(0, 12)
              .map(
                (f) => `<tr>
                  <td>${esc(f.goal)}</td>
                  <td class="mono">${f.total}</td>
                  <td class="mono">${Math.round((f.success_rate || 0) * 100)}%</td>
                  <td class="mono">${Math.round((f.heal_rate || 0) * 100)}%</td>
                  <td>${
                    f.flaky
                      ? `<span class="badge badge-s2">Flaky</span>`
                      : f.fail_count > 0
                        ? `<span class="badge badge-fail">要修正</span>`
                        : `<span class="badge badge-pass">安定</span>`
                  }</td>
                </tr>`,
              )
              .join("")}
          </tbody>
        </table>`
      : `<div class="empty-state">集計できる実行履歴がありません。</div>`;
  }

  const models = fw.local_weigh_models || [];
  const baseSelect = $("#train-base-select");
  if (baseSelect) {
    const prev = baseSelect.value;
    const opts = models.map((m) => ({ value: m.dir, label: `${m.name} (${m.dir})` }));
    for (const name of ["weigh-4b-base", "weigh-2b-base"]) {
      opts.unshift({ value: name, label: name + " (built-in)" });
    }
    const preferred = models.find((m) => m.scope === "user" && m.name === fw.weigh_model);
    const initial = preferred?.dir || fw.weigh_model;
    baseSelect.innerHTML = opts
      .map((o) => `<option value="${esc(o.value)}">${esc(o.label)}</option>`)
      .join("");
    const selected = baseSelect.dataset.model === fw.weigh_model && prev ? prev : initial;
    if (opts.some((o) => o.value === selected)) baseSelect.value = selected;
    baseSelect.dataset.model = fw.weigh_model;
  }

  $("#flywheel-models-table").innerHTML = models.length
    ? `<table class="data-table">
        <thead><tr><th>モデル名</th><th>スコープ</th><th>ベースモデル</th><th>学習方式</th><th>較正設定</th></tr></thead>
        <tbody>
          ${models
            .map((m) => {
              const cal = Object.entries(m.calibration || {})
                .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : Number(v).toFixed(2)}`)
                .join(", ");
              const scopeBadge =
                m.scope === "project"
                  ? `<span class="badge badge-s0">プロジェクト専用</span>`
                  : `<span class="badge badge-neutral">${m.scope === "user" ? "ユーザー" : "共有ベース"}</span>`;
              return `<tr>
                <td class="mono"><strong>${esc(m.name)}</strong></td>
                <td>${scopeBadge}</td>
                <td class="mono muted">${esc(m.base_model)}</td>
                <td>${m.has_adapter ? `<span class="badge badge-s1">LoRA 学習済</span>` : `<span class="badge badge-neutral">ベース</span>`}</td>
                <td class="mono muted">${esc(cal || "-")}</td>
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>`
    : `<div class="empty-state">ローカルに学習済みモデルがありません。</div>`;
}

export function initFlywheelView() {
  $("#btn-refresh-flywheel").addEventListener("click", loadFlywheel);

  $("#form-export").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/flywheel/export", {
        method: "POST",
        body: {
          out_name: fd.get("out_name"),
          source_filter: fd.get("source_filter"),
          only_succeeded: fd.get("only_succeeded") === "true",
        },
      });
      $("#export-result").textContent = `${res.exported} 件を書き出しました`;
      $("#train-jsonl-input").value = res.out_path;
      toast(`教師データを ${res.exported} 件書き出しました`);
    } catch (err) {
      toast(err.message, true);
    }
  });

  $("#form-train").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      const res = await api("/api/flywheel/train", {
        method: "POST",
        body: {
          base_model_dir: fd.get("base_model_dir"),
          train_jsonl: fd.get("train_jsonl"),
          calib_jsonl: fd.get("calib_jsonl") || null,
          out_name: fd.get("out_name"),
          epochs: Number(fd.get("epochs") || 2),
          lr: Number(fd.get("lr") || 2e-5),
        },
      });
      $("#train-result").textContent = `学習を開始しました`;
      trackJob(res.job_id);
      pollStatus();
    } catch (err) {
      toast(err.message, true);
    }
  });
}
