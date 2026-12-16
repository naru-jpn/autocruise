"""Missing `accessibilityIdentifier` / `resource-id` testability-debt report generator."""

from __future__ import annotations

import base64
import html
import re
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from autocruise.core.models import Element, Frame, TraceStep
from autocruise.evidence.store import index_recent_trace_steps as _index_trace_frames
from autocruise.evidence.store import load_trace_steps
from autocruise.scenarios.models import Scenario, is_resource_label

ReportFormat = Literal["html", "md", "json"]
MissingIdSeverity = Literal["critical", "recommended"]

_ASCII_SLUG_RE = re.compile(r"[^a-zA-Z0-9]+")


class MissingIdItem(BaseModel):
    """One deduplicated UI element that lacks an explicit `id` (`accessibilityIdentifier`)."""

    severity: MissingIdSeverity
    action: str
    step_numbers: list[int] = Field(default_factory=list)
    intent: str = ""
    current_locator: str = ""
    app: str = ""
    platform: str = ""
    reason: str = ""
    suggested_id: str = ""
    x: float | None = None
    y: float | None = None
    frame: Frame | None = None
    screen_width: float = 393.0
    screen_height: float = 852.0
    frame_path: str | None = None
    frame_rel_url: str | None = None


class MissingIdReport(BaseModel):
    """Aggregated report of UI controls missing explicit accessibility IDs."""

    source_name: str
    app: str = ""
    platform: str = ""
    generated_at: str = Field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    critical_count: int = 0
    recommended_count: int = 0
    items: list[MissingIdItem] = Field(default_factory=list)


def _infer_screen_dims(
    elements: list[Element], fallback_w: float = 393.0, fallback_h: float = 852.0
) -> tuple[float, float]:
    max_w, max_h = fallback_w, fallback_h
    for el in elements:
        if el.frame is not None:
            max_w = max(max_w, el.frame.x + el.frame.width)
            max_h = max(max_h, el.frame.y + el.frame.height)
    return max_w, max_h


def _suggest_id(text: str, intent: str, step_no: int) -> str:
    clean = text.strip()
    if clean and is_resource_label(clean):
        return clean
    if clean and all(ord(c) < 128 for c in clean):
        slug = _ASCII_SLUG_RE.sub("_", clean.lower()).strip("_")
        if slug:
            return f"btn_{slug[:28]}"
    if intent and all(ord(c) < 128 for c in intent):
        slug = _ASCII_SLUG_RE.sub("_", intent.lower()).strip("_")
        if slug:
            return f"btn_{slug[:28]}"
    return f"btn_step_{step_no:02d}"


def _find_matching_trace_step(
    indexed_runs: list[tuple[Path, str, list[TraceStep]]],
    *,
    action: str,
    intent: str,
    locator_text: str,
    x: float | None,
    y: float | None,
) -> tuple[Path, str, TraceStep] | None:
    """Best-effort lookup of a recorded frame matching a scenario step."""
    # Prefer exact matches even when an earlier run contains a partial match.
    partial = None
    for run_dir, rel, steps in indexed_runs:
        for st in steps:
            act = st.decision.action
            if act.kind != action:
                continue
            if (
                action == "tap_xy"
                and x is not None
                and y is not None
                and act.x is not None
                and act.y is not None
                and abs(act.x - x) <= 2
                and abs(act.y - y) <= 2
            ):
                return run_dir, rel, st
            text_matches = (
                action == "tap"
                and act.target is not None
                and 0 <= act.target < len(st.elements)
                and locator_text
                and " ".join(st.elements[act.target].text.split()) == " ".join(locator_text.split())
            )
            if text_matches and (not intent or st.goal == intent):
                return run_dir, rel, st
            if partial is None and (text_matches or (intent and st.goal == intent)):
                partial = run_dir, rel, st
    return partial


def build_missing_id_report_from_scenario(
    scenario: Scenario,
    *,
    runs_dir: Path | None = None,
    weak_only: bool = False,
) -> MissingIdReport:
    """Inspect a `Scenario` and collect all UI controls lacking an explicit `id`."""
    indexed_runs = _index_trace_frames(runs_dir)
    dedup: dict[str, MissingIdItem] = {}

    for idx, st in enumerate(scenario.steps):
        step_no = idx + 1
        if st.action == "tap_xy":
            if st.tap_xy_reason == "canvas":
                continue
            key = f"tap_xy:{st.x}:{st.y}:{st.intent}"
            if key in dedup:
                dedup[key].step_numbers.append(step_no)
                continue
            matched = _find_matching_trace_step(
                indexed_runs,
                action="tap_xy",
                intent=st.intent,
                locator_text="",
                x=st.x,
                y=st.y,
            )
            frame_path: str | None = None
            frame_rel_url: str | None = None
            sw, sh = 393.0, 852.0
            if matched is not None:
                rdir, rel, tst = matched
                fp = rdir / tst.image
                if fp.is_file():
                    frame_path = str(fp)
                    frame_rel_url = f"/api/runs/{rel}/{tst.image}"
                sw, sh = _infer_screen_dims(tst.elements)
            dedup[key] = MissingIdItem(
                severity="critical",
                action="tap_xy",
                step_numbers=[step_no],
                intent=st.intent or "（操作意図未記入）",
                current_locator=f"tap_xy({st.x}, {st.y})",
                app=scenario.app,
                platform=scenario.platform,
                reason="ボタンに accessibilityIdentifier (id) が無いため絶対座標で指定されており、機種・画面サイズが変わると空振りします。",
                suggested_id=_suggest_id("", st.intent, step_no),
                x=st.x,
                y=st.y,
                screen_width=sw,
                screen_height=sh,
                frame_path=frame_path,
                frame_rel_url=frame_rel_url,
            )
            continue

        if st.action == "tap":
            loc = st.locator
            if loc is not None and loc.id.strip():
                continue
            has_text = bool(loc is not None and (loc.text.strip() or loc.selector.strip()))
            if weak_only and has_text:
                continue

            severity: MissingIdSeverity = "recommended" if has_text else "critical"
            label_text = (loc.text if loc else "").strip()
            current_loc = (
                f'text="{label_text}"'
                if label_text
                else (loc.selector if loc and loc.selector else "（locator未設定）")
            )
            key = f"tap:{current_loc}:{st.intent}"
            if key in dedup:
                dedup[key].step_numbers.append(step_no)
                continue

            matched = _find_matching_trace_step(
                indexed_runs,
                action="tap",
                intent=st.intent,
                locator_text=label_text,
                x=None,
                y=None,
            )
            frame_path = None
            frame_rel_url = None
            frame_box = loc.frame if loc else None
            sw, sh = 393.0, 852.0
            if matched is not None:
                rdir, rel, tst = matched
                fp = rdir / tst.image
                if fp.is_file():
                    frame_path = str(fp)
                    frame_rel_url = f"/api/runs/{rel}/{tst.image}"
                sw, sh = _infer_screen_dims(tst.elements)
                if tst.decision.action.target is not None and 0 <= tst.decision.action.target < len(
                    tst.elements
                ):
                    el_f = tst.elements[tst.decision.action.target].frame
                    if el_f is not None:
                        frame_box = el_f

            reason = (
                "ID・テキストともに未設定のため座標依存になっています。accessibilityIdentifier (id) を付与してください。"
                if not has_text
                else (
                    "画像リソース名に依存しています。将来のアセット名変更に備え accessibilityIdentifier (id) の明示付与を推奨します。"
                    if is_resource_label(label_text)
                    else "表示テキスト依存です。文言変更や多言語化で壊れないよう accessibilityIdentifier (id) の付与を推奨します。"
                )
            )
            dedup[key] = MissingIdItem(
                severity=severity,
                action="tap",
                step_numbers=[step_no],
                intent=st.intent or label_text or "（操作意図未記入）",
                current_locator=current_loc,
                app=scenario.app,
                platform=scenario.platform,
                reason=reason,
                suggested_id=_suggest_id(label_text, st.intent, step_no),
                frame=frame_box,
                screen_width=sw,
                screen_height=sh,
                frame_path=frame_path,
                frame_rel_url=frame_rel_url,
            )

    items = sorted(
        dedup.values(),
        key=lambda it: (0 if it.severity == "critical" else 1, it.step_numbers[0]),
    )
    return MissingIdReport(
        source_name=scenario.name,
        app=scenario.app,
        platform=scenario.platform,
        critical_count=sum(1 for i in items if i.severity == "critical"),
        recommended_count=sum(1 for i in items if i.severity == "recommended"),
        items=items,
    )


def build_missing_id_report_from_traces(
    trace_files: list[Path],
    *,
    name: str = "trace-report",
    runs_dir: Path | None = None,
    weak_only: bool = False,
) -> MissingIdReport:
    """Inspect one or more `trace.jsonl` files for tapped elements lacking `id`."""
    dedup: dict[str, MissingIdItem] = {}
    app_name = ""
    platform = ""

    for tf in trace_files:
        run_dir = tf.parent
        rel: str | None = None
        if runs_dir is not None:
            try:
                rel = run_dir.relative_to(runs_dir).as_posix()
            except ValueError:
                rel = None
        for st in load_trace_steps(tf):
            if not app_name and st.current_app:
                app_name = st.current_app
            if not platform and st.platform:
                platform = st.platform
            act = st.decision.action
            fp = run_dir / st.image
            frame_path = str(fp) if fp.is_file() else None
            frame_rel_url = f"/api/runs/{rel}/{st.image}" if (rel and fp.is_file()) else None
            sw, sh = _infer_screen_dims(st.elements)

            if act.kind == "tap_xy":
                key = f"tap_xy:{act.x}:{act.y}:{st.goal}"
                if key in dedup:
                    dedup[key].step_numbers.append(st.step)
                    continue
                dedup[key] = MissingIdItem(
                    severity="critical",
                    action="tap_xy",
                    step_numbers=[st.step],
                    intent=st.goal,
                    current_locator=f"tap_xy({act.x}, {act.y})",
                    app=st.current_app or app_name,
                    platform=st.platform or platform,
                    reason="座標指定（tap_xy）で実行された操作です。ネイティブ UI ボタンであれば accessibilityIdentifier (id) を付与してください。",
                    suggested_id=_suggest_id("", st.goal, st.step),
                    x=act.x,
                    y=act.y,
                    screen_width=sw,
                    screen_height=sh,
                    frame_path=frame_path,
                    frame_rel_url=frame_rel_url,
                )
            elif act.kind == "tap" and act.target is not None and 0 <= act.target < len(st.elements):
                el = st.elements[act.target]
                if el.id.strip():
                    continue
                has_text = bool(el.text.strip() or el.selector.strip())
                if weak_only and has_text:
                    continue
                label_text = " ".join(el.text.split())
                current_loc = f'text="{label_text}"' if label_text else (el.selector or "（無名要素）")
                key = f"tap:{current_loc}:{st.goal}"
                if key in dedup:
                    dedup[key].step_numbers.append(st.step)
                    continue
                dedup[key] = MissingIdItem(
                    severity="recommended" if has_text else "critical",
                    action="tap",
                    step_numbers=[st.step],
                    intent=st.goal,
                    current_locator=current_loc,
                    app=st.current_app or app_name,
                    platform=st.platform or platform,
                    reason="accessibilityIdentifier (id) が未設定です。",
                    suggested_id=_suggest_id(label_text, st.goal, st.step),
                    frame=el.frame,
                    screen_width=sw,
                    screen_height=sh,
                    frame_path=frame_path,
                    frame_rel_url=frame_rel_url,
                )

    items = sorted(
        dedup.values(),
        key=lambda it: (0 if it.severity == "critical" else 1, it.step_numbers[0]),
    )
    return MissingIdReport(
        source_name=name,
        app=app_name,
        platform=platform,
        critical_count=sum(1 for i in items if i.severity == "critical"),
        recommended_count=sum(1 for i in items if i.severity == "recommended"),
        items=items,
    )


def render_missing_id_markdown(report: MissingIdReport) -> str:
    """Render `MissingIdReport` as GitHub Issue / Slack-ready Markdown."""
    id_attr = (
        "resource-id / contentDescription"
        if report.platform.lower() == "android"
        else "accessibilityIdentifier"
    )
    lines = [
        f"# ID 未設定レポート: `{report.source_name}`",
        "",
        f"- **対象アプリ**: `{report.app or '-'}` ({report.platform or '-'})",
        f"- **生成日時**: {report.generated_at}",
        f"- **要対応（座標依存・critical）**: **{report.critical_count} 件**",
        f"- **推奨（テキスト依存・recommended）**: **{report.recommended_count} 件**",
        f"- **推奨アクション**: 対象ボタンに `{id_attr}` を付与してください。",
        "",
    ]
    if not report.items:
        lines.append("ID 未設定の操作ステップはありません。")
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "| 優先度 | ステップ | 操作意図 | 現在の指定 | 推奨 ID 案 |",
            "|---|---|---|---|---|",
        ]
    )
    for it in report.items:
        sev = "🔴 要対応" if it.severity == "critical" else "🟡 推奨"
        steps_str = ", ".join(f"#{n:02d}" for n in it.step_numbers)
        lines.append(f"| {sev} | {steps_str} | {it.intent} | `{it.current_locator}` | `{it.suggested_id}` |")

    lines.append("")
    lines.append("## 詳細")
    for idx, it in enumerate(report.items, start=1):
        sev = "要対応 (Critical)" if it.severity == "critical" else "推奨 (Recommended)"
        steps_str = ", ".join(f"#{n:02d}" for n in it.step_numbers)
        lines.append(f"### {idx}. {it.intent} [{sev}]")
        lines.append(f"- ステップ: {steps_str}")
        lines.append(f"- 現在の指定: `{it.current_locator}`")
        lines.append(f"- 理由: {it.reason}")
        lines.append(f"- 推奨 `{id_attr}` 案: `{it.suggested_id}`")
        if it.frame_path:
            lines.append(f"- 参照スクリーンショット: `{it.frame_path}`")
        lines.append("")

    return "\n".join(lines)


def _embed_image_data_uri(frame_path: str | None) -> str | None:
    if not frame_path:
        return None
    p = Path(frame_path)
    if not p.is_file():
        return None
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def render_missing_id_html(report: MissingIdReport) -> str:
    """Render a self-contained single-file HTML report with red-box / crosshair SVG overlays."""
    id_attr = "resource-id" if report.platform.lower() == "android" else "accessibilityIdentifier"
    cards_html: list[str] = []
    for idx, it in enumerate(report.items, start=1):
        data_uri = _embed_image_data_uri(it.frame_path)
        steps_str = ", ".join(f"#{n:02d}" for n in it.step_numbers)
        sev_cls = "sev-crit" if it.severity == "critical" else "sev-rec"
        sev_label = "要対応（座標依存）" if it.severity == "critical" else "推奨（テキスト依存）"

        overlay_svg = ""
        sw = max(1.0, it.screen_width)
        sh = max(1.0, it.screen_height)
        if it.frame is not None and it.frame.width > 0 and it.frame.height > 0:
            overlay_svg = (
                f'<svg class="ov" viewBox="0 0 {sw} {sh}" preserveAspectRatio="none">'
                f'<rect x="{it.frame.x}" y="{it.frame.y}" width="{it.frame.width}" height="{it.frame.height}" '
                f'rx="6" fill="rgba(190,18,60,0.16)" stroke="#BE123C" stroke-width="4" />'
                f"</svg>"
            )
        elif it.x is not None and it.y is not None:
            overlay_svg = (
                f'<svg class="ov" viewBox="0 0 {sw} {sh}" preserveAspectRatio="none">'
                f'<circle cx="{it.x}" cy="{it.y}" r="18" fill="rgba(190,18,60,0.2)" stroke="#BE123C" stroke-width="4" />'
                f'<line x1="{it.x - 26}" y1="{it.y}" x2="{it.x + 26}" y2="{it.y}" stroke="#BE123C" stroke-width="3" />'
                f'<line x1="{it.x}" y1="{it.y - 26}" x2="{it.x}" y2="{it.y + 26}" stroke="#BE123C" stroke-width="3" />'
                f"</svg>"
            )

        img_block = (
            f'<div class="shot"><img src="{data_uri}" alt="Step frame" />{overlay_svg}</div>'
            if data_uri
            else '<div class="shot shot-empty">スクリーンショット未取得（一度再生すると自動添付されます）</div>'
        )
        cards_html.append(
            f"""
            <article class="card {sev_cls}">
              <div class="card-shot">{img_block}</div>
              <div class="card-body">
                <div class="card-head">
                  <span class="badge {sev_cls}">{sev_label}</span>
                  <span class="mono muted">Step {html.escape(steps_str)}</span>
                </div>
                <h3>{idx}. {html.escape(it.intent)}</h3>
                <p class="reason">{html.escape(it.reason)}</p>
                <dl class="kv">
                  <dt>現在の指定</dt><dd class="mono">{html.escape(it.current_locator)}</dd>
                  <dt>推奨 {html.escape(id_attr)}</dt><dd class="mono id-pill">{html.escape(it.suggested_id)}</dd>
                </dl>
              </div>
            </article>
            """
        )

    body_content = (
        "\n".join(cards_html)
        if cards_html
        else '<div class="empty">ID 未設定の操作ステップはありません。</div>'
    )

    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>ID 未設定レポート - {html.escape(report.source_name)}</title>
<style>
  body {{ margin:0; padding:28px; background:#F5F7FA; color:#141A23; font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Segoe UI",sans-serif; font-size:14px; line-height:1.55; }}
  .wrap {{ max-width:960px; margin:0 auto; }}
  header {{ background:#FFF; border:1px solid #E2E6EE; border-radius:10px; padding:18px 22px; margin-bottom:18px; }}
  h1 {{ margin:0 0 8px; font-size:19px; }}
  .meta {{ display:flex; flex-wrap:wrap; gap:14px; color:#5A6577; font-size:13px; }}
  .mono {{ font-family:"SF Mono",ui-monospace,Menlo,monospace; }}
  .muted {{ color:#6E7B8F; }}
  .summary {{ display:flex; gap:12px; margin-top:12px; }}
  .stat {{ padding:6px 12px; border-radius:6px; font-weight:600; font-size:13px; }}
  .stat-crit {{ background:#FFF1F2; color:#BE123C; border:1px solid #FECDD3; }}
  .stat-rec {{ background:#FFFBEB; color:#B45309; border:1px solid #FDE68A; }}
  .card {{ display:grid; grid-template-columns:220px 1fr; gap:18px; background:#FFF; border:1px solid #E2E6EE; border-radius:10px; padding:16px; margin-bottom:14px; }}
  .card.sev-crit {{ border-color:#FECDD3; }}
  .shot {{ position:relative; background:#11161F; border-radius:8px; overflow:hidden; border:1px solid #CBD3DF; }}
  .shot img {{ display:block; width:100%; height:auto; }}
  .shot .ov {{ position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }}
  .shot-empty {{ padding:28px 12px; color:#9CA3AF; text-align:center; font-size:12px; }}
  .card-head {{ display:flex; align-items:center; gap:10px; margin-bottom:6px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:4px; font-size:11.5px; font-weight:600; }}
  .badge.sev-crit {{ background:#FFF1F2; color:#BE123C; border:1px solid #FECDD3; }}
  .badge.sev-rec {{ background:#FFFBEB; color:#B45309; border:1px solid #FDE68A; }}
  h3 {{ margin:0 0 6px; font-size:15.5px; }}
  .reason {{ margin:0 0 12px; color:#434E5E; font-size:13px; }}
  .kv {{ display:grid; grid-template-columns:160px 1fr; gap:6px 10px; margin:0; font-size:13px; }}
  .kv dt {{ color:#6E7B8F; }}
  .kv dd {{ margin:0; }}
  .id-pill {{ display:inline-block; padding:1px 8px; background:#ECFDF5; color:#0F766E; border:1px solid #A7F3D0; border-radius:4px; }}
  .empty {{ padding:32px; text-align:center; background:#FFF; border:1px solid #E2E6EE; border-radius:10px; color:#6E7B8F; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>ID 未設定レポート: <span class="mono">{html.escape(report.source_name)}</span></h1>
    <div class="meta">
      <span>アプリ: <strong class="mono">{html.escape(report.app or "-")}</strong></span>
      <span>OS: <strong class="mono">{html.escape(report.platform or "-")}</strong></span>
      <span>生成日時: {html.escape(report.generated_at)}</span>
    </div>
    <div class="summary">
      <span class="stat stat-crit">要対応（座標依存）: {report.critical_count} 件</span>
      <span class="stat stat-rec">推奨（テキスト依存）: {report.recommended_count} 件</span>
    </div>
  </header>
  {body_content}
</div>
</body>
</html>
"""


def write_missing_id_report(
    report: MissingIdReport,
    out_path: Path,
    *,
    fmt: ReportFormat | None = None,
) -> Path:
    """Write `report` to `out_path` in HTML, Markdown, or JSON format."""
    resolved_fmt: ReportFormat
    if fmt is not None:
        resolved_fmt = fmt
    else:
        ext = out_path.suffix.lower()
        if ext in (".md", ".markdown"):
            resolved_fmt = "md"
        elif ext == ".json":
            resolved_fmt = "json"
        else:
            resolved_fmt = "html"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if resolved_fmt == "md":
        out_path.write_text(render_missing_id_markdown(report), encoding="utf-8")
    elif resolved_fmt == "json":
        out_path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    else:
        out_path.write_text(render_missing_id_html(report), encoding="utf-8")
    return out_path
