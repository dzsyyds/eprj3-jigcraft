"""嘉立创面板定制（亚克力前面板）DXF / SVG 1:1 联产导出器。

生成与 3D 壳体嵌入式沉台槽严格匹配的：
1. ``faceplate.dxf``（AutoCAD R2010，mm 单位）：
   - ``OUTLINE`` (color=7): 圆角外框闭合轮廓
   - ``CUTOUT`` (color=1): 四角螺丝通孔、EC11 旋钮轴孔、立式排母/自定义开孔
   - ``WINDOW_CLEAR`` (color=4): 显示屏透明视窗与 LED 导光留白区
   - ``SILKSCREEN_REF`` (color=3): 器件位号/名称与刻字丝印参考
2. ``faceplate.svg``（1:1 mm viewBox，已做 Y 轴向下翻转对齐屏幕坐标）。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import ezdxf
import svgwrite

from jigcraft.cad.mold_engine import PcbFeatureSummary


def _rounded_rect_points(
    cx: float,
    cy: float,
    w: float,
    h: float,
    r: float,
    arc_steps: int = 8,
) -> list[tuple[float, float]]:
    """生成逆时针闭合圆角矩形顶点序列（不含重复尾点）。"""
    rr = max(0.0, min(float(r), min(w, h) * 0.48))
    x0, x1 = cx - w * 0.5, cx + w * 0.5
    y0, y1 = cy - h * 0.5, cy + h * 0.5
    if rr < 0.05:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    corners = [
        (x1 - rr, y0 + rr, -math.pi * 0.5, 0.0),
        (x1 - rr, y1 - rr, 0.0, math.pi * 0.5),
        (x0 + rr, y1 - rr, math.pi * 0.5, math.pi),
        (x0 + rr, y0 + rr, math.pi, math.pi * 1.5),
    ]
    pts: list[tuple[float, float]] = []
    for ccx, ccy, a0, a1 in corners:
        for i in range(arc_steps + 1):
            a = a0 + (a1 - a0) * (i / arc_steps)
            pts.append((ccx + rr * math.cos(a), ccy + rr * math.sin(a)))
    return pts


def export_acrylic_faceplate(
    *,
    center_xy: tuple[float, float],
    recess_w_mm: float,
    recess_h_mm: float,
    corner_radius_mm: float,
    thickness_mm: float,
    tolerance_mm: float,
    feat: PcbFeatureSummary,
    corner_holes: list[tuple[float, float]],
    fastener_type: str,
    header_cutouts: list[dict[str, Any]] | None = None,
    top_cutouts: list[Any] | None = None,
    engrave_text: str = "",
    project_name: str = "JigCraft",
    slope_deg: float = 0.0,
    out_dir: str | Path,
) -> dict[str, Any]:
    """导出 1:1 亚克力面板 DXF 与 SVG 文件，返回完整元数据。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    tol = max(0.1, min(0.6, float(tolerance_mm)))
    slope = max(0.0, min(35.0, float(slope_deg)))
    y_scale = 1.0 / max(0.5, math.cos(math.radians(slope))) if slope > 0.5 else 1.0

    panel_w = max(8.0, float(recess_w_mm) - 2.0 * tol)
    panel_h = max(8.0, (float(recess_h_mm) - 2.0 * tol) * y_scale)
    cr = max(0.4, min(float(corner_radius_mm), min(panel_w, panel_h) * 0.35))

    cx0, cy0 = float(center_xy[0]), float(center_xy[1])

    def to_local(wx: float, wy: float) -> tuple[float, float]:
        lx = panel_w * 0.5 + (float(wx) - cx0)
        ly = panel_h * 0.5 + (float(wy) - cy0) * y_scale
        return (lx, ly)

    def inside_panel(lx: float, ly: float, margin: float = 1.2) -> bool:
        return margin <= lx <= panel_w - margin and margin <= ly <= panel_h - margin

    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # millimeters
    msp = doc.modelspace()

    layers_def = [
        ("OUTLINE", 7),
        ("CUTOUT", 1),
        ("WINDOW_CLEAR", 4),
        ("SILKSCREEN_REF", 3),
    ]
    for lname, color in layers_def:
        if lname not in doc.layers:
            doc.layers.add(lname, color=color)

    dwg = svgwrite.Drawing(
        filename=str(out / "faceplate.svg"),
        size=(f"{panel_w:.3f}mm", f"{panel_h:.3f}mm"),
        viewBox=f"0 0 {panel_w:.3f} {panel_h:.3f}",
        profile="tiny",
    )

    def svg_pt(lx: float, ly: float) -> tuple[float, float]:
        return (round(lx, 3), round(panel_h - ly, 3))

    def svg_poly_pts(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [svg_pt(px, py) for px, py in pts]

    # 背景轻 tint 方便预览
    outline_pts = _rounded_rect_points(panel_w * 0.5, panel_h * 0.5, panel_w, panel_h, cr)
    msp.add_lwpolyline(outline_pts, close=True, dxfattribs={"layer": "OUTLINE"})
    dwg.add(
        dwg.polygon(
            points=svg_poly_pts(outline_pts),
            fill="#e0f2fe",
            fill_opacity=0.35,
            stroke="#0f172a",
            stroke_width=0.28,
        )
    )

    cutout_count = 0
    clear_window_count = 0

    # 1. 四角螺丝孔（仅在非 snap_fit 且位于面板边界内时打孔）
    if fastener_type != "snap_fit":
        hole_r = 1.65 if fastener_type in ("m3_screw", "pin") else 1.2
        for hx, hy in corner_holes:
            lx, ly = to_local(hx, hy)
            if inside_panel(lx, ly, margin=hole_r + 0.5):
                msp.add_circle((lx, ly), radius=hole_r, dxfattribs={"layer": "CUTOUT"})
                sx, sy = svg_pt(lx, ly)
                dwg.add(
                    dwg.circle(
                        center=(sx, sy),
                        r=round(hole_r, 3),
                        fill="#ffffff",
                        stroke="#dc2626",
                        stroke_width=0.25,
                    )
                )
                cutout_count += 1

    # 2. 语义特征：显示视窗 / 旋钮轴孔 / 按键丝印参考
    for sf in feat.semantic_features:
        lx, ly = to_local(sf.x_mm, sf.y_mm)
        if not inside_panel(lx, ly, margin=1.0):
            continue
        if sf.kind == "display":
            dw = max(2.0, float(sf.width_mm) + 0.6)
            dh = max(2.0, float(sf.height_mm) + 0.6) * y_scale
            wpts = _rounded_rect_points(lx, ly, dw, dh, min(0.8, min(dw, dh) * 0.2))
            msp.add_lwpolyline(wpts, close=True, dxfattribs={"layer": "WINDOW_CLEAR"})
            dwg.add(
                dwg.polygon(
                    points=svg_poly_pts(wpts),
                    fill="#ffffff",
                    fill_opacity=0.85,
                    stroke="#0284c7",
                    stroke_width=0.28,
                    stroke_dasharray="1.2,0.8",
                )
            )
            sx, sy = svg_pt(lx, ly)
            msp.add_text(
                f"{sf.designator} CLEAR",
                height=1.8,
                dxfattribs={"layer": "SILKSCREEN_REF"},
            ).set_placement((lx, ly), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
            dwg.add(
                dwg.text(
                    f"{sf.designator}",
                    insert=(sx, sy + 0.7),
                    text_anchor="middle",
                    font_size="2.0px",
                    fill="#0369a1",
                    font_family="sans-serif",
                )
            )
            clear_window_count += 1
        elif sf.kind == "rotary":
            shaft_r = 3.8  # EC11 M7 轴套
            msp.add_circle((lx, ly), radius=shaft_r, dxfattribs={"layer": "CUTOUT"})
            sx, sy = svg_pt(lx, ly)
            dwg.add(
                dwg.circle(
                    center=(sx, sy),
                    r=shaft_r,
                    fill="#ffffff",
                    stroke="#dc2626",
                    stroke_width=0.28,
                )
            )
            # 刻度参考环
            dwg.add(
                dwg.circle(
                    center=(sx, sy),
                    r=shaft_r + 1.6,
                    fill="none",
                    stroke="#16a34a",
                    stroke_width=0.18,
                    stroke_dasharray="0.9,0.7",
                )
            )
            msp.add_text(
                sf.designator,
                height=1.6,
                dxfattribs={"layer": "SILKSCREEN_REF"},
            ).set_placement(
                (lx, ly - shaft_r - 2.2),
                align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER,
            )
            dwg.add(
                dwg.text(
                    sf.designator,
                    insert=(sx, sy + shaft_r + 2.6),
                    text_anchor="middle",
                    font_size="1.8px",
                    fill="#15803d",
                    font_family="sans-serif",
                )
            )
            cutout_count += 1
        elif sf.kind == "button":
            bw = max(3.6, float(sf.width_mm) + 0.4)
            bh = max(3.6, float(sf.height_mm) + 0.4) * y_scale
            bpts = _rounded_rect_points(lx, ly, bw, bh, 0.8)
            msp.add_lwpolyline(bpts, close=True, dxfattribs={"layer": "SILKSCREEN_REF"})
            dwg.add(
                dwg.polygon(
                    points=svg_poly_pts(bpts),
                    fill="none",
                    stroke="#16a34a",
                    stroke_width=0.22,
                    stroke_dasharray="0.8,0.6",
                )
            )
            sx, sy = svg_pt(lx, ly)
            dwg.add(
                dwg.text(
                    sf.designator,
                    insert=(sx, sy + 0.6),
                    text_anchor="middle",
                    font_size="1.6px",
                    fill="#15803d",
                    font_family="sans-serif",
                )
            )

    # 3. LED 导光留白圆
    for led in feat.leds:
        lx, ly = to_local(led.x_mm, led.y_mm)
        if not inside_panel(lx, ly, margin=0.8):
            continue
        lr = max(1.2, float(led.radius_mm))
        msp.add_circle((lx, ly), radius=lr, dxfattribs={"layer": "WINDOW_CLEAR"})
        sx, sy = svg_pt(lx, ly)
        dwg.add(
            dwg.circle(
                center=(sx, sy),
                r=round(lr, 3),
                fill="#fef9c3",
                fill_opacity=0.85,
                stroke="#0284c7",
                stroke_width=0.22,
            )
        )
        clear_window_count += 1

    # 4. 立式排母 / 排针开孔
    for hc in header_cutouts or []:
        lx, ly = to_local(float(hc["x_mm"]), float(hc["y_mm"]))
        hw = max(1.5, float(hc["width_mm"]))
        hh = max(1.5, float(hc["height_mm"])) * y_scale
        if not inside_panel(lx, ly, margin=0.8):
            continue
        hpts = _rounded_rect_points(lx, ly, hw, hh, min(0.8, min(hw, hh) * 0.25))
        msp.add_lwpolyline(hpts, close=True, dxfattribs={"layer": "CUTOUT"})
        dwg.add(
            dwg.polygon(
                points=svg_poly_pts(hpts),
                fill="#ffffff",
                stroke="#dc2626",
                stroke_width=0.25,
            )
        )
        cutout_count += 1

    # 5. 自定义顶盖开窗
    for co in top_cutouts or []:
        ox = float(getattr(co, "offset_x_mm", 0.0))
        oy = float(getattr(co, "offset_y_mm", 0.0))
        cw = max(2.0, float(getattr(co, "width_mm", 12.0)))
        ch = max(2.0, float(getattr(co, "height_mm", 8.0))) * y_scale
        shape = str(getattr(co, "shape", "rect"))
        lx, ly = to_local(cx0 + ox, cy0 + oy)
        if not inside_panel(lx, ly, margin=0.8):
            continue
        if shape == "circle":
            cr_cut = max(1.2, min(cw, ch) * 0.5)
            msp.add_circle((lx, ly), radius=cr_cut, dxfattribs={"layer": "CUTOUT"})
            sx, sy = svg_pt(lx, ly)
            dwg.add(
                dwg.circle(
                    center=(sx, sy),
                    r=round(cr_cut, 3),
                    fill="#ffffff",
                    stroke="#dc2626",
                    stroke_width=0.25,
                )
            )
        else:
            cpts = _rounded_rect_points(lx, ly, cw, ch, 0.8)
            msp.add_lwpolyline(cpts, close=True, dxfattribs={"layer": "CUTOUT"})
            dwg.add(
                dwg.polygon(
                    points=svg_poly_pts(cpts),
                    fill="#ffffff",
                    stroke="#dc2626",
                    stroke_width=0.25,
                )
            )
        cutout_count += 1

    # 6. 标题/刻字丝印参考
    title_label = (engrave_text or "").strip() or project_name
    if title_label:
        ty_local = max(2.6, min(panel_h - 2.6, 3.2))
        msp.add_text(
            title_label[:24],
            height=2.2,
            dxfattribs={"layer": "SILKSCREEN_REF"},
        ).set_placement(
            (panel_w * 0.5, ty_local),
            align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER,
        )
        sx, sy = svg_pt(panel_w * 0.5, ty_local)
        dwg.add(
            dwg.text(
                title_label[:24],
                insert=(sx, sy + 0.7),
                text_anchor="middle",
                font_size="2.2px",
                fill="#0f172a",
                font_family="sans-serif",
            )
        )

    dxf_path = out / "faceplate.dxf"
    svg_path = out / "faceplate.svg"
    doc.saveas(str(dxf_path))
    dwg.save()

    return {
        "dxf_path": str(dxf_path),
        "svg_path": str(svg_path),
        "panel_width_mm": round(panel_w, 3),
        "panel_height_mm": round(panel_h, 3),
        "recess_width_mm": round(float(recess_w_mm), 3),
        "recess_height_mm": round(float(recess_h_mm), 3),
        "thickness_mm": round(float(thickness_mm), 2),
        "tolerance_mm": round(tol, 2),
        "slope_deg": round(slope, 2),
        "cutout_count": cutout_count,
        "clear_window_count": clear_window_count,
        "layers": [name for name, _ in layers_def],
    }
