"""2D 镜像叠加核验 SVG 生成器。

并排展示 DUT 底面视图与 1:1 针床底板顶面镜像视图，标注最小针距与镜像坐标误差，
用于肉眼及自动化核验镜像翻转与点位对齐准确性。
"""

from __future__ import annotations

import html
import math
from pathlib import Path

from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan


def render_overlay_svg(dut_ir: DutIR, plan: ProbePlan, output_path: str | Path | None = None) -> str:
    """生成自包含的 2D 镜像叠加核验 SVG 字符串，可选写入文件。"""
    min_x, min_y, max_x, max_y = dut_ir.outline.bbox_mm
    bw = max(10.0, max_x - min_x)
    bh = max(10.0, max_y - min_y)

    scale = 6.0  # 1 mm -> 6 px
    pad_px = 42.0
    gap_px = 70.0
    panel_w = bw * scale + 2 * pad_px
    panel_h = bh * scale + 2 * pad_px
    header_h = 64.0
    footer_h = 84.0
    total_w = panel_w * 2 + gap_px
    total_h = header_h + panel_h + footer_h

    def to_left_px(x_mm: float, y_mm: float) -> tuple[float, float]:
        # 左图：DUT 原始俯视坐标（Y 轴在 SVG 中向下翻转）
        px = pad_px + (x_mm - min_x) * scale
        py = header_h + pad_px + (max_y - y_mm) * scale
        return round(px, 2), round(py, 2)

    def to_right_px(x_mm: float, y_mm: float) -> tuple[float, float]:
        # 右图：针床底板顶面坐标（x_mm 已经过镜像）
        px = panel_w + gap_px + pad_px + (x_mm - min_x) * scale
        py = header_h + pad_px + (max_y - y_mm) * scale
        return round(px, 2), round(py, 2)

    # 计算镜像回算最大误差
    max_mirror_err = 0.0
    for pr in plan.probes:
        reconstructed_dut_x = 2.0 * plan.mirror_axis_x_mm - pr.carrier_x_mm
        err = math.hypot(reconstructed_dut_x - pr.dut_x_mm, pr.carrier_y_mm - pr.dut_y_mm)
        max_mirror_err = max(max_mirror_err, err)

    # 板框多边形路径
    left_outline_pts = " ".join(
        f"{x},{y}" for x, y in (to_left_px(px, py) for px, py in dut_ir.outline.points_mm)
    )
    right_outline_pts = " ".join(
        f"{x},{y}"
        for x, y in (
            to_right_px(2.0 * plan.mirror_axis_x_mm - px, py) for px, py in dut_ir.outline.points_mm
        )
    )

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w:.0f}" height="{total_h:.0f}" viewBox="0 0 {total_w:.0f} {total_h:.0f}">',
        '<rect width="100%" height="100%" fill="#0f172a"/>',
        f'<text x="24" y="28" fill="#f8fafc" font-family="Segoe UI, sans-serif" font-size="16" font-weight="600">eprj3-jigcraft 2D 镜像核验图 — {html.escape(plan.project_name)}</text>',
        f'<text x="24" y="48" fill="#94a3b8" font-family="Segoe UI, sans-serif" font-size="12">'
        f'针型: {plan.default_probe_type} (最小间距 {PROBE_SPECS[plan.default_probe_type].min_pitch_mm} mm) | '
        f'定位: {plan.alignment_strategy} | 命中: {len(plan.probes)}/{len(plan.target_nets)} | '
        f'最大镜像误差: {max_mirror_err:.6f} mm</text>',
        # 左右面板标题
        f'<text x="{pad_px:.1f}" y="{header_h + 18:.1f}" fill="#38bdf8" font-family="Segoe UI, sans-serif" font-size="13" font-weight="600">DUT 原板坐标 (目标测试焊盘)</text>',
        f'<text x="{panel_w + gap_px + pad_px:.1f}" y="{header_h + 18:.1f}" fill="#34d399" font-family="Segoe UI, sans-serif" font-size="13" font-weight="600">针床底板顶面 (X 轴镜像 Pogo-Pin)</text>',
        # 板框
        f'<polygon points="{left_outline_pts}" fill="#1e293b" stroke="#38bdf8" stroke-width="2"/>',
        f'<polygon points="{right_outline_pts}" fill="#1e293b" stroke="#34d399" stroke-width="2"/>',
    ]

    # 对称轴虚线
    axis_lx, _ = to_left_px(plan.mirror_axis_x_mm, min_y)
    axis_rx, _ = to_right_px(plan.mirror_axis_x_mm, min_y)
    lines.append(
        f'<line x1="{axis_lx}" y1="{header_h + pad_px - 8}" x2="{axis_lx}" y2="{header_h + panel_h - pad_px + 8}" stroke="#475569" stroke-dasharray="4 4"/>'
    )
    lines.append(
        f'<line x1="{axis_rx}" y1="{header_h + pad_px - 8}" x2="{axis_rx}" y2="{header_h + panel_h - pad_px + 8}" stroke="#475569" stroke-dasharray="4 4"/>'
    )

    # 绘制底层参考焊盘（浅灰小点）
    for p in dut_ir.pads:
        if p.is_exposed_bottom:
            lx, ly = to_left_px(p.x_mm, p.y_mm)
            lines.append(f'<circle cx="{lx}" cy="{ly}" r="2.2" fill="#475569"/>')

    # 绘制安装孔
    for mh in dut_ir.mounting_holes:
        r_px = max(3.0, (mh.diameter_mm / 2.0) * scale)
        lx, ly = to_left_px(mh.x_mm, mh.y_mm)
        rx, ry = to_right_px(2.0 * plan.mirror_axis_x_mm - mh.x_mm, mh.y_mm)
        lines.append(f'<circle cx="{lx}" cy="{ly}" r="{r_px:.1f}" fill="none" stroke="#eab308" stroke-width="1.5"/>')
        lines.append(f'<circle cx="{rx}" cy="{ry}" r="{r_px:.1f}" fill="none" stroke="#eab308" stroke-width="1.5"/>')

    # 绘制探针点位
    for pr in plan.probes:
        spec = PROBE_SPECS[pr.probe_type]
        r_px = max(3.5, (spec.pad_dia_mm / 2.0) * scale)
        lx, ly = to_left_px(pr.dut_x_mm, pr.dut_y_mm)
        rx, ry = to_right_px(pr.carrier_x_mm, pr.carrier_y_mm)
        color = "#22c55e" if pr.probe_type == plan.default_probe_type else "#f59e0b"
        lines.append(f'<circle cx="{lx}" cy="{ly}" r="{r_px:.1f}" fill="{color}" fill-opacity="0.35" stroke="{color}" stroke-width="1.8"/>')
        lines.append(f'<text x="{lx + r_px + 2:.1f}" y="{ly + 3:.1f}" fill="#e2e8f0" font-family="Consolas, monospace" font-size="10">P{pr.probe_index}:{html.escape(pr.net)}</text>')
        lines.append(f'<circle cx="{rx}" cy="{ry}" r="{r_px:.1f}" fill="{color}" fill-opacity="0.35" stroke="{color}" stroke-width="1.8"/>')
        lines.append(f'<text x="{rx + r_px + 2:.1f}" y="{ry + 3:.1f}" fill="#e2e8f0" font-family="Consolas, monospace" font-size="10">P{pr.probe_index}</text>')

    # 绘制建议测试点（红色虚线圆）
    for iss in plan.issues:
        if iss.suggested_testpoint_mm is not None:
            sx, sy = to_left_px(iss.suggested_testpoint_mm[0], iss.suggested_testpoint_mm[1])
            lines.append(f'<circle cx="{sx}" cy="{sy}" r="5" fill="none" stroke="#ef4444" stroke-width="1.8" stroke-dasharray="3 2"/>')
            lines.append(f'<text x="{sx + 7:.1f}" y="{sy + 3:.1f}" fill="#fca5a5" font-family="Consolas, monospace" font-size="10">建议TP:{html.escape(iss.net)}</text>')

    # 底部状态摘要
    min_d_str = f"{plan.min_inter_probe_distance_mm:.2f} mm" if plan.min_inter_probe_distance_mm is not None else "N/A"
    status_color = "#4ade80" if plan.ok else "#f87171"
    status_text = "PASS (全部约束满足)" if plan.ok else f"BLOCKED ({len([i for i in plan.issues if i.severity == 'error'])} 项错误需处理)"
    lines.append(
        f'<text x="24" y="{total_h - 46:.0f}" fill="{status_color}" font-family="Segoe UI, sans-serif" font-size="13" font-weight="600">状态: {status_text} | 实测最小探针中心距: {min_d_str}</text>'
    )
    lines.append(
        f'<text x="24" y="{total_h - 24:.0f}" fill="#94a3b8" font-family="Segoe UI, sans-serif" font-size="11">'
        f'板框尺寸: {dut_ir.outline.width_mm:.2f} × {dut_ir.outline.height_mm:.2f} mm | 镜像对称轴 X = {plan.mirror_axis_x_mm:.3f} mm</text>'
    )
    lines.append("</svg>")

    svg = "\n".join(lines)
    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(svg, encoding="utf-8")
    return svg
