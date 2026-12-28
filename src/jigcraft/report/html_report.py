"""独立单文件交互式工程验收报告 (report.html) 生成器。

特性：
- 零外部 CDN 依赖（内联 CSS / 原生 JS / 内联 2D SVG 叠加图 / Base64 3D 多视图渲染图）
- 严禁系统彩色 Emoji，全部采用单色线性 SVG 图标与高对比工业级状态标签
- 支持探针排针表实时过滤、CSV 剪贴板复制、pinout.json 一键导出
"""

from __future__ import annotations

import base64
import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from jigcraft.cad.builder_b123d import CadBuildResult
from jigcraft.cad.interference import InterferenceReport
from jigcraft.eda.carrier_pcb import CarrierPcbResult
from jigcraft.eda.dxf_sync import DxfSyncResult
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.report.test_script_gen import classify_net, export_pinout_json


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _badge(label: str, tone: str) -> str:
    return f'<span class="badge badge-{tone}">{_esc(label)}</span>'


def generate_html_report(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    output_path: str | Path,
    carrier_result: CarrierPcbResult | None = None,
    cad_result: CadBuildResult | None = None,
    interference_report: InterferenceReport | None = None,
    dxf_sync_result: DxfSyncResult | None = None,
    overlay_svg_path: str | Path | None = None,
    preview_png_path: str | Path | None = None,
    pinout_data: dict[str, Any] | None = None,
) -> Path:
    """生成自包含单文件交互式 HTML 工程报告。"""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    if pinout_data is None:
        pinout_data = export_pinout_json(probe_plan, out.parent / "pinout.json")

    svg_markup = '<div class="empty-visual">未提供 2D 镜像叠加图 (overlay.svg)</div>'
    if overlay_svg_path and Path(overlay_svg_path).exists():
        svg_raw = Path(overlay_svg_path).read_text(encoding="utf-8")
        if "<svg" in svg_raw:
            svg_markup = svg_raw[svg_raw.find("<svg") :]

    png_markup = '<div class="empty-visual">未提供 3D 多视图渲染图 (preview_views.png)</div>'
    if preview_png_path and Path(preview_png_path).exists():
        b64 = base64.b64encode(Path(preview_png_path).read_bytes()).decode("ascii")
        png_markup = f'<img src="data:image/png;base64,{b64}" alt="3D Multi-view Render" class="preview-img" />'

    # 综合就绪判定
    all_ok = (
        probe_plan.ok
        and (carrier_result is None or (carrier_result.drc_passed and carrier_result.routing_rate >= 1.0))
        and (interference_report is None or interference_report.ok)
        and (dxf_sync_result is None or dxf_sync_result.ok)
    )
    overall_badge = _badge("READY FOR MFG", "pass") if all_ok else _badge("ACTION REQUIRED", "warn")

    # KPI 数据
    pitch_str = (
        f"{probe_plan.min_inter_probe_distance_mm:.2f} mm"
        if probe_plan.min_inter_probe_distance_mm is not None
        else "N/A"
    )
    if carrier_result is not None:
        drc_kpi = f"{carrier_result.drc_violations} 违规"
        drc_sub = f"布通率 {carrier_result.routing_rate:.0%} · 镜像误差 {carrier_result.max_mirror_error_mm:.4f} mm"
        drc_tone = "pass" if carrier_result.drc_passed else "fail"
    else:
        drc_kpi = "未运行"
        drc_sub = "仅离线规划 / 3D 生成"
        drc_tone = "neutral"

    if interference_report is not None:
        intf_kpi = f"{interference_report.total_interference_volume_mm3:.3f} mm³"
        wt_ok = all(p.is_watertight for p in interference_report.parts)
        intf_sub = f"水密性: {'全部水密' if wt_ok else '存在破损'} · 冲突 {len(interference_report.clashes)} 项"
        intf_tone = "pass" if interference_report.ok else "fail"
    else:
        intf_kpi = "未运行"
        intf_sub = "未执行 3D 干涉门禁"
        intf_tone = "neutral"

    align_label = "安装孔定位" if probe_plan.alignment_strategy == "mounting_holes" else "L 型角限位槽"

    # 探针表格行
    pin_rows: list[str] = []
    for pin in pinout_data.get("pins", []):
        ncls = str(pin.get("net_class", "signal"))
        pin_rows.append(
            f'<tr data-search="{_esc((pin["net"] + " " + pin["designator"] + " " + ncls + " " + pin["header_pin"]).lower())}">'
            f'<td class="mono">{_esc(pin["header_pin"])}</td>'
            f'<td class="mono">P{int(pin["probe_index"])}</td>'
            f'<td><strong>{_esc(pin["net"])}</strong></td>'
            f'<td><span class="pill pill-{_esc(ncls)}">{_esc(ncls.upper())}</span></td>'
            f'<td class="mono">{_esc(pin["probe_type"])}</td>'
            f'<td class="mono">{_esc(pin["designator"])}.{_esc(pin["pad_number"])}</td>'
            f'<td class="num mono">({pin["dut_x_mm"]:.3f}, {pin["dut_y_mm"]:.3f})</td>'
            f'<td class="num mono">({pin["carrier_x_mm"]:.3f}, {pin["carrier_y_mm"]:.3f})</td>'
            f"</tr>"
        )

    # 诊断条目
    diag_items: list[str] = []
    for iss in probe_plan.issues:
        tone = "fail" if iss.severity == "error" else "warn"
        diag_items.append(
            f'<div class="diag-item diag-{tone}">'
            f'<div class="diag-head">{_badge(iss.code, tone)} <strong>{_esc(iss.net)}</strong></div>'
            f'<p>{_esc(iss.message)}</p>'
            + (f'<p class="muted">建议: {_esc(iss.suggested_action)}</p>' if iss.suggested_action else "")
            + "</div>"
        )
    if interference_report is not None:
        for w in interference_report.warnings:
            diag_items.append(
                f'<div class="diag-item diag-warn"><div class="diag-head">{_badge("3D_WARNING", "warn")}</div><p>{_esc(w)}</p></div>'
            )
        for cl in interference_report.clashes:
            diag_items.append(
                f'<div class="diag-item diag-fail"><div class="diag-head">{_badge("3D_CLASH", "fail")} '
                f'<strong>{_esc(cl.part)} &lt;-&gt; {_esc(cl.target_designator)}</strong> '
                f'<span class="mono">({cl.volume_mm3:.2f} mm³)</span></div>'
                f'<p>{_esc(cl.suggestion)}</p></div>'
            )
    if dxf_sync_result is not None:
        for cv in dxf_sync_result.diff.clearance_violations:
            diag_items.append(
                f'<div class="diag-item diag-fail"><div class="diag-head">{_badge(cv.kind.upper(), "fail")} '
                f'<strong>{_esc(cv.designator)} ({_esc(cv.net)})</strong></div><p>{_esc(cv.message)}</p></div>'
            )
    if not diag_items:
        diag_items.append(
            '<div class="diag-item diag-pass"><div class="diag-head">'
            + _badge("ALL GATES CLEAN", "pass")
            + "</div><p>探针规划、电气净距与 3D 布尔干涉检查均未发现异常。</p></div>"
        )

    # 交付物清单
    artifact_rows: list[str] = []
    if cad_result is not None:
        for label, path_val in (
            ("Tray STEP", cad_result.tray_step),
            ("Lid STEP", cad_result.lid_step),
            ("Assembly STEP", cad_result.assembly_step),
            ("Tray STL", cad_result.tray_stl),
            ("Lid STL", cad_result.lid_stl),
            ("Tray 3MF", cad_result.tray_3mf),
            ("Lid 3MF", cad_result.lid_3mf),
        ):
            artifact_rows.append(f'<tr><td>{_esc(label)}</td><td class="mono path-cell">{_esc(path_val)}</td></tr>')
        sw_dir = Path(cad_result.tray_step).parent / "solidworks"
        if sw_dir.exists():
            for sw_name in ("jig_assembly_ap214.step", "jig_layout_1to1.dxf", "rebuild_sw.bas"):
                p = sw_dir / sw_name
                if p.exists():
                    artifact_rows.append(f'<tr><td>SolidWorks ({_esc(sw_name)})</td><td class="mono path-cell">{_esc(p)}</td></tr>')
    artifact_rows.append(f'<tr><td>Pinout JSON</td><td class="mono path-cell">{_esc(out.parent / "pinout.json")}</td></tr>')
    artifact_rows.append(f'<tr><td>Test Runner Script</td><td class="mono path-cell">{_esc(out.parent / "test_runner.py")}</td></tr>')

    pinout_json_escaped = (
        json.dumps(pinout_data, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{_esc(dut_ir.project_name)} — eprj3-jigcraft 工程验收报告</title>
<style>
  :root {{
    --bg: #f6f8fa;
    --surface: #ffffff;
    --surface-muted: #f0f3f6;
    --border: #d0d7de;
    --text: #1f2328;
    --text-muted: #59636e;
    --accent: #0969da;
    --pass-bg: #dafbe1;
    --pass-fg: #116329;
    --warn-bg: #fff8c5;
    --warn-fg: #7d4e00;
    --fail-bg: #ffebe9;
    --fail-fg: #a40e26;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }}
  .container {{ max-width: 1360px; margin: 0 auto; padding: 24px; }}
  .header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 16px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 20px 24px;
    margin-bottom: 20px;
  }}
  .brand-row {{ display: flex; align-items: center; gap: 12px; }}
  .brand-icon {{ width: 32px; height: 32px; color: var(--accent); flex-shrink: 0; }}
  .header h1 {{ margin: 0; font-size: 20px; font-weight: 700; }}
  .header .sub {{ font-size: 13px; color: var(--text-muted); margin-top: 2px; }}
  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 20px;
  }}
  .kpi-card {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--text-muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.03em; }}
  .kpi-val {{ font-size: 20px; font-weight: 700; margin: 6px 0 4px; font-variant-numeric: tabular-nums; }}
  .kpi-sub {{ font-size: 12px; color: var(--text-muted); }}
  .kpi-pass .kpi-val {{ color: var(--pass-fg); }}
  .kpi-fail .kpi-val {{ color: var(--fail-fg); }}
  .panel {{
    background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
    padding: 18px 20px; margin-bottom: 20px;
  }}
  .panel-header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px;
    margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--border);
  }}
  .panel-title {{ display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 700; margin: 0; }}
  .icon-sm {{ width: 18px; height: 18px; color: var(--text-muted); }}
  .visual-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 16px; }}
  .visual-box {{
    border: 1px solid var(--border); border-radius: 8px; background: var(--surface-muted);
    padding: 12px; display: flex; flex-direction: column; gap: 8px;
  }}
  .visual-box h3 {{ margin: 0; font-size: 13px; color: var(--text-muted); font-weight: 600; }}
  .svg-wrap svg {{ width: 100%; height: auto; max-height: 400px; display: block; border-radius: 6px; }}
  .preview-img {{ width: 100%; height: auto; border-radius: 6px; border: 1px solid var(--border); display: block; }}
  .empty-visual {{ padding: 48px 16px; text-align: center; color: var(--text-muted); font-size: 13px; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .search-input {{
    padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; min-width: 220px;
  }}
  .btn {{
    padding: 6px 12px; border: 1px solid var(--border); background: var(--surface); color: var(--text);
    border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer;
  }}
  .btn:hover {{ background: var(--surface-muted); }}
  .btn-primary {{ background: var(--accent); border-color: var(--accent); color: #ffffff; }}
  .btn-primary:hover {{ opacity: 0.92; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; }}
  th {{ font-size: 12px; color: var(--text-muted); font-weight: 600; background: var(--surface-muted); }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }}
  .num {{ font-variant-numeric: tabular-nums; }}
  .path-cell {{ word-break: break-all; color: var(--text-muted); }}
  .badge {{
    display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700; letter-spacing: 0.03em;
  }}
  .badge-pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
  .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
  .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
  .badge-neutral {{ background: var(--surface-muted); color: var(--text-muted); }}
  .pill {{
    display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 11px; font-weight: 600;
  }}
  .pill-ground {{ background: #eaeef2; color: #24292f; }}
  .pill-power {{ background: #ffebe9; color: #a40e26; }}
  .pill-bus {{ background: #ddf4ff; color: #0969da; }}
  .pill-signal {{ background: #fbefff; color: #8250df; }}
  .diag-list {{ display: flex; flex-direction: column; gap: 10px; }}
  .diag-item {{ border: 1px solid var(--border); border-left-width: 4px; border-radius: 6px; padding: 10px 14px; }}
  .diag-item p {{ margin: 6px 0 0; font-size: 13px; }}
  .diag-item .muted {{ color: var(--text-muted); font-size: 12px; }}
  .diag-pass {{ border-left-color: #1a7f37; }}
  .diag-warn {{ border-left-color: #bf8700; }}
  .diag-fail {{ border-left-color: #cf222e; }}
</style>
</head>
<body>
<div class="container">
  <header class="header">
    <div class="brand-row">
      <svg class="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <rect x="3" y="3" width="18" height="18" rx="2"></rect>
        <circle cx="8" cy="8" r="1.5"></circle>
        <circle cx="16" cy="8" r="1.5"></circle>
        <circle cx="8" cy="16" r="1.5"></circle>
        <circle cx="16" cy="16" r="1.5"></circle>
      </svg>
      <div>
        <h1>{_esc(dut_ir.project_name)} — DFT 针床治具与板壳协同报告</h1>
        <div class="sub">eprj3-jigcraft · 来源: {_esc(dut_ir.source_mode)} · 生成时间: {_esc(generated_at)}</div>
      </div>
    </div>
    <div>{overall_badge}</div>
  </header>

  <section class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">被测板尺寸</div>
      <div class="kpi-val">{dut_ir.outline.width_mm:.2f} × {dut_ir.outline.height_mm:.2f} mm</div>
      <div class="kpi-sub">板厚 {dut_ir.outline.thickness_mm:.2f} mm · 器件 {len(dut_ir.components)} 个</div>
    </div>
    <div class="kpi-card {'kpi-pass' if probe_plan.ok else 'kpi-fail'}">
      <div class="kpi-label">探针覆盖率 ({_esc(probe_plan.default_probe_type)})</div>
      <div class="kpi-val">{len(probe_plan.probes)} / {len(probe_plan.target_nets)} ({probe_plan.coverage_ratio:.0%})</div>
      <div class="kpi-sub">最小探针间距: {_esc(pitch_str)}</div>
    </div>
    <div class="kpi-card kpi-{drc_tone}">
      <div class="kpi-label">镜像底板 PCB DRC</div>
      <div class="kpi-val">{_esc(drc_kpi)}</div>
      <div class="kpi-sub">{_esc(drc_sub)}</div>
    </div>
    <div class="kpi-card kpi-{intf_tone}">
      <div class="kpi-label">3D 布尔干涉门禁</div>
      <div class="kpi-val">{_esc(intf_kpi)}</div>
      <div class="kpi-sub">{_esc(intf_sub)}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">机械定位策略</div>
      <div class="kpi-val">{_esc(align_label)}</div>
      <div class="kpi-sub">镜像轴 X = {probe_plan.mirror_axis_x_mm:.3f} mm</div>
    </div>
  </section>

  <section class="panel">
    <div class="panel-header">
      <h2 class="panel-title">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7z"></path>
          <circle cx="12" cy="12" r="3"></circle>
        </svg>
        2D 镜像叠加与 3D 多视图渲染核验
      </h2>
    </div>
    <div class="visual-grid">
      <div class="visual-box">
        <h3>2D DUT 底面焊盘 vs 镜像针床坐标 (overlay.svg)</h3>
        <div class="svg-wrap">{svg_markup}</div>
      </div>
      <div class="visual-box">
        <h3>3D 等轴测 / 俯视 / 正视 / 剖面干涉检查 (preview_views.png)</h3>
        {png_markup}
      </div>
    </div>
  </section>

  <section class="panel">
    <div class="panel-header">
      <h2 class="panel-title">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <line x1="8" y1="6" x2="21" y2="6"></line>
          <line x1="8" y1="12" x2="21" y2="12"></line>
          <line x1="8" y1="18" x2="21" y2="18"></line>
          <line x1="3" y1="6" x2="3.01" y2="6"></line>
          <line x1="3" y1="12" x2="3.01" y2="12"></line>
          <line x1="3" y1="18" x2="3.01" y2="18"></line>
        </svg>
        探针与引出排针映射表 ({len(pinout_data.get('pins', []))} 针)
      </h2>
      <div class="toolbar">
        <input id="pinSearch" class="search-input" type="text" placeholder="筛选网络 / 位号 / 分类..." />
        <button id="copyCsvBtn" class="btn" type="button">复制 CSV</button>
        <button id="dlJsonBtn" class="btn btn-primary" type="button">下载 pinout.json</button>
      </div>
    </div>
    <div style="overflow-x:auto;">
      <table id="pinTable">
        <thead>
          <tr>
            <th>引出排针</th>
            <th>探针编号</th>
            <th>网络名称</th>
            <th>网络分类</th>
            <th>针型</th>
            <th>源焊盘</th>
            <th>DUT 坐标 (mm)</th>
            <th>镜像底板坐标 (mm)</th>
          </tr>
        </thead>
        <tbody>
          {''.join(pin_rows) if pin_rows else '<tr><td colspan="8" style="text-align:center;color:#59636e;">无可用探针记录</td></tr>'}
        </tbody>
      </table>
    </div>
  </section>

  <section class="panel">
    <div class="panel-header">
      <h2 class="panel-title">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path>
        </svg>
        门禁诊断与协同差异
      </h2>
    </div>
    <div class="diag-list">{''.join(diag_items)}</div>
  </section>

  <section class="panel">
    <div class="panel-header">
      <h2 class="panel-title">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
          <polyline points="14 2 14 8 20 8"></polyline>
        </svg>
        工程交付物清单
      </h2>
    </div>
    <table>
      <thead><tr><th>交付项</th><th>路径</th></tr></thead>
      <tbody>{''.join(artifact_rows)}</tbody>
    </table>
  </section>
</div>

<script>
(function() {{
  const pinoutData = {pinout_json_escaped};
  const searchEl = document.getElementById('pinSearch');
  const rows = Array.from(document.querySelectorAll('#pinTable tbody tr[data-search]'));
  if (searchEl) {{
    searchEl.addEventListener('input', function() {{
      const q = searchEl.value.trim().toLowerCase();
      rows.forEach(function(tr) {{
        const hay = tr.getAttribute('data-search') || '';
        tr.style.display = !q || hay.indexOf(q) !== -1 ? '' : 'none';
      }});
    }});
  }}

  const copyBtn = document.getElementById('copyCsvBtn');
  if (copyBtn) {{
    function csvCell(v) {{
      let s = String(v == null ? '' : v);
      if (/^[=+\\-@\\t\\r]/.test(s)) {{
        s = "'" + s;
      }}
      if (/[",\\n\\r]/.test(s)) {{
        return '"' + s.replace(/"/g, '""') + '"';
      }}
      return s;
    }}
    copyBtn.addEventListener('click', function() {{
      const lines = ['header_pin,probe_index,net,net_class,probe_type,source,dut_x_mm,dut_y_mm,carrier_x_mm,carrier_y_mm'];
      (pinoutData.pins || []).forEach(function(p) {{
        lines.push([
          p.header_pin, 'P' + p.probe_index, p.net, p.net_class, p.probe_type,
          p.designator + '.' + p.pad_number, p.dut_x_mm, p.dut_y_mm, p.carrier_x_mm, p.carrier_y_mm
        ].map(csvCell).join(','));
      }});
      const text = lines.join('\\n');
      if (navigator.clipboard && navigator.clipboard.writeText) {{
        navigator.clipboard.writeText(text).then(function() {{
          copyBtn.textContent = '已复制';
          setTimeout(function() {{ copyBtn.textContent = '复制 CSV'; }}, 1500);
        }});
      }}
    }});
  }}

  const dlBtn = document.getElementById('dlJsonBtn');
  if (dlBtn) {{
    dlBtn.addEventListener('click', function() {{
      const blob = new Blob([JSON.stringify(pinoutData, null, 2)], {{ type: 'application/json' }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'pinout.json';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }});
  }}
}})();
</script>
</body>
</html>
"""
    out.write_text(html_doc, encoding="utf-8")
    return out
