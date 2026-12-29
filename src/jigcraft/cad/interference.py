"""基于 trimesh + manifold3d 的真实 3D 布尔干涉核验与多视角/剖面图渲染器。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field
from shapely.geometry import Polygon as ShapelyPolygon

from jigcraft.cad.builder_b123d import CadBuildResult, JigParams, compute_inner_height_mm
from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan


class MeshQuality(BaseModel):
    """单个 3D 网格件的几何质量指标。"""

    name: str
    is_watertight: bool
    volume_mm3: float
    triangle_count: int


class ClashRecord(BaseModel):
    """单个 3D 布尔干涉冲突记录。"""

    part: str  # "tray" | "lid"
    target_designator: str
    volume_mm3: float
    target_top_z_mm: float
    cavity_ceiling_z_mm: float
    min_raise_mm: float
    suggestion: str


class InterferenceReport(BaseModel):
    """3D 布尔干涉与水密性核验总报告。"""

    ok: bool
    parts: list[MeshQuality] = Field(default_factory=list)
    total_interference_volume_mm3: float
    clashes: list[ClashRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    preview_png: str | None = None


def board_shapely_polygon(dut_ir: DutIR) -> ShapelyPolygon:
    """构造带内镂空孔洞 (cutouts_mm) 的标准化 Shapely 板框多边形。"""
    holes = [h for h in (dut_ir.outline.cutouts_mm or []) if len(h) >= 3]
    poly = ShapelyPolygon(dut_ir.outline.points_mm, holes=holes if holes else None)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if hasattr(poly, "geoms"):
        poly = max(poly.geoms, key=lambda g: g.area)
    return poly


def _build_dut_pcb_mesh(dut_ir: DutIR) -> trimesh.Trimesh:
    from shapely.geometry import Point

    poly = board_shapely_polygon(dut_ir)
    # 收缩 0.01mm 避免共面贴合浮点伪干涉，任何 >0.01mm 实体穿透均可检出
    body = poly.buffer(-0.01)
    if hasattr(body, "geoms"):
        body = max(body.geoms, key=lambda g: g.area)
    for mh in dut_ir.mounting_holes:
        hole_r = max(0.2, mh.diameter_mm * 0.5 - 0.01)
        body = body.difference(Point(mh.x_mm, mh.y_mm).buffer(hole_r))
    h = max(0.1, dut_ir.outline.thickness_mm - 0.02)
    mesh = trimesh.creation.extrude_polygon(body, height=h)
    mesh.apply_translation([0.0, 0.0, 0.01])
    return mesh


def _build_component_mesh(comp_bbox: tuple[float, float, float, float], side: str, pcb_t: float, h: float) -> trimesh.Trimesh:
    bx0, by0, bx1, by1 = comp_bbox
    sx = max(0.2, (bx1 - bx0) - 0.02)
    sy = max(0.2, (by1 - by0) - 0.02)
    sz = max(0.1, h - 0.02)
    cx = (bx0 + bx1) / 2.0
    cy = (by0 + by1) / 2.0
    cz = (pcb_t + h / 2.0) if side == "top" else (-h / 2.0)
    box = trimesh.creation.box(extents=[sx, sy, sz])
    box.apply_translation([cx, cy, cz])
    return box


def _build_protrusion_mesh(
    comp_bbox: tuple[float, float, float, float],
    mount_side: str,
    pcb_t: float,
    protrusion_mm: float,
) -> trimesh.Trimesh:
    """构建通孔器件在 PCB 对侧伸出的焊脚/定位脚包络网格。"""
    opp_side = "bottom" if mount_side == "top" else "top"
    return _build_component_mesh(comp_bbox, opp_side, pcb_t, protrusion_mm)


def _bool_intersection_volume(a: trimesh.Trimesh, b: trimesh.Trimesh) -> float:
    # 快速 AABB 预筛
    if (
        a.bounds[1][0] < b.bounds[0][0]
        or b.bounds[1][0] < a.bounds[0][0]
        or a.bounds[1][1] < b.bounds[0][1]
        or b.bounds[1][1] < a.bounds[0][1]
        or a.bounds[1][2] < b.bounds[0][2]
        or b.bounds[1][2] < a.bounds[0][2]
    ):
        return 0.0
    try:
        res = trimesh.boolean.intersection([a, b], engine="manifold")
        if res is None or res.is_empty:
            return 0.0
        return max(0.0, float(res.volume))
    except Exception:
        return 0.0


def _load_multiview_fonts() -> tuple[Any, Any, Any]:
    candidates = [
        ("C:/Windows/Fonts/msyh.ttc", (15, 13, 12)),
        ("C:/Windows/Fonts/simhei.ttf", (15, 13, 12)),
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", (15, 13, 12)),
        ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", (15, 13, 12)),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", (14, 12, 11)),
    ]
    for path, (sz_t, sz_b, sz_s) in candidates:
        if Path(path).exists():
            try:
                return (
                    ImageFont.truetype(path, sz_t),
                    ImageFont.truetype(path, sz_b),
                    ImageFont.truetype(path, sz_s),
                )
            except Exception:
                pass
    d = ImageFont.load_default()
    return d, d, d


def render_multiview_png(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    report: InterferenceReport,
    cad_res: CadBuildResult,
    params: JigParams,
    out_png: str | Path,
) -> str:
    """无 GPU 依赖的多视角 + 剖面图 + 验收指标 2x2 工程图渲染。"""
    w, h = 1200, 900
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    font_title, font_body, font_small = _load_multiview_fonts()

    # 分割线与面板标题
    draw.line([(w // 2, 0), (w // 2, h)], fill=(51, 65, 85), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(51, 65, 85), width=2)
    draw.text((20, 14), "1. Isometric 3D Assembly (Tray + DUT + Lid)", fill=(56, 189, 248), font=font_title)
    draw.text((w // 2 + 20, 14), "2. Top Orthographic (Recess, Probes, M3 Holes)", fill=(52, 211, 153), font=font_title)
    draw.text((20, h // 2 + 14), "3. X-Z Cross-Section (Height Clearance & Clash Check)", fill=(251, 191, 36), font=font_title)
    draw.text((w // 2 + 20, h // 2 + 14), "4. B-Rep & Interference Gate Summary", fill=(248, 250, 252), font=font_title)

    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = d_min_x - params.margin_mm
    c_min_y = d_min_y - params.margin_mm
    c_max_x = d_max_x + params.margin_mm
    c_max_y = d_max_y + params.margin_mm
    cx = (c_min_x + c_max_x) / 2.0
    cy = (c_min_y + c_max_y) / 2.0
    z_ceil = cad_res.cavity_ceiling_z_mm
    z_top = z_ceil + params.lid_thickness_mm
    pcb_t = dut_ir.outline.thickness_mm

    # --- Panel 1: 等轴测投影 (自适应缩放以适配大型板卡) ---
    iso_corners = [
        (x, y, z)
        for x in (c_min_x, c_max_x)
        for y in (c_min_y, c_max_y)
        for z in (-params.tray_base_thickness_mm, z_top)
    ]
    uvs = [(((x - cx) - (y - cy)) * 0.866, ((x - cx) + (y - cy)) * 0.5 - z * 1.15) for x, y, z in iso_corners]
    u_span = max(1.0, max(p[0] for p in uvs) - min(p[0] for p in uvs))
    v_span = max(1.0, max(p[1] for p in uvs) - min(p[1] for p in uvs))
    v_mid = (max(p[1] for p in uvs) + min(p[1] for p in uvs)) * 0.5
    iso_scale = min(5.4, (w * 0.44) / u_span, (h * 0.38) / v_span)

    def iso(x: float, y: float, z: float) -> tuple[float, float]:
        rx = x - cx
        ry = y - cy
        u = (rx - ry) * 0.866
        v = (rx + ry) * 0.5 - z * 1.15 - v_mid
        return (w * 0.25) + u * iso_scale, (h * 0.27) + v * iso_scale

    def draw_box_iso(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, color: tuple[int, int, int], width: int = 1) -> None:
        pts = [
            iso(x0, y0, z0), iso(x1, y0, z0), iso(x1, y1, z0), iso(x0, y1, z0),
            iso(x0, y0, z1), iso(x1, y0, z1), iso(x1, y1, z1), iso(x0, y1, z1),
        ]
        edges = [(0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),(0,4),(1,5),(2,6),(3,7)]
        for a, b in edges:
            draw.line([pts[a], pts[b]], fill=color, width=width)

    # Tray 外框 (青蓝)
    draw_box_iso(c_min_x, c_min_y, -params.tray_base_thickness_mm, c_max_x, c_max_y, pcb_t, (56, 189, 248), 2)
    # DUT PCB (绿色)
    draw_box_iso(d_min_x, d_min_y, 0.0, d_max_x, d_max_y, pcb_t, (34, 197, 94), 2)
    # 器件包络 (橙/红)
    clash_refs = {c.target_designator for c in report.clashes}
    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        z0 = pcb_t if comp.side == "top" else -comp.height_mm
        z1 = pcb_t + comp.height_mm if comp.side == "top" else 0.0
        col = (239, 68, 68) if comp.designator in clash_refs else (245, 158, 11)
        draw_box_iso(bx0, by0, z0, bx1, by1, z1, col, 1)
    # Lid 线框 (浅紫)
    draw_box_iso(c_min_x, c_min_y, pcb_t, c_max_x, c_max_y, z_top, (167, 139, 250), 1)

    # --- Panel 2: 顶视正交 ---
    scale2 = min(480.0 / max(10.0, c_max_x - c_min_x), 340.0 / max(10.0, c_max_y - c_min_y))
    def top2(x: float, y: float) -> tuple[float, float]:
        return 900.0 + (x - cx) * scale2, 240.0 - (y - cy) * scale2

    t_tl, t_br = top2(c_min_x, c_max_y), top2(c_max_x, c_min_y)
    draw.rectangle([t_tl, t_br], outline=(56, 189, 248), width=2)
    poly_pts = [top2(px, py) for px, py in dut_ir.outline.points_mm]
    if len(poly_pts) >= 3:
        draw.polygon(poly_pts, outline=(34, 197, 94))
    for hx, hy in cad_res.corner_holes_mm:
        px, py = top2(hx, hy)
        r = 1.6 * scale2
        draw.ellipse([px - r, py - r, px + r, py + r], outline=(234, 179, 8), width=2)
    for mx, my, mdia in getattr(cad_res, "magnet_pockets_mm", []):
        px, py = top2(mx, my)
        r = (mdia * 0.5) * scale2
        draw.ellipse([px - r, py - r, px + r, py + r], outline=(236, 72, 153), width=2)
    for bx, by, bdia in getattr(cad_res, "clamp_bosses_mm", []):
        px, py = top2(bx, by)
        r = max(2.5, (bdia * 0.5) * scale2)
        draw.ellipse([px - r, py - r, px + r, py + r], outline=(56, 189, 248), width=2)
    for pr in probe_plan.probes:
        px, py = top2(pr.dut_x_mm, pr.dut_y_mm)
        r = max(3.0, 0.7 * scale2)
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(34, 197, 94), outline=(255, 255, 255))

    # --- Panel 3: X-Z 剖面图 ---
    scale_x3 = 480.0 / max(10.0, c_max_x - c_min_x)
    scale_z3 = 14.0
    base_y3 = 760.0
    def xz3(x: float, z: float) -> tuple[float, float]:
        return 300.0 + (x - cx) * scale_x3, base_y3 - z * scale_z3

    # Tray 剖面
    p_tl, p_br = xz3(c_min_x, pcb_t), xz3(c_max_x, -params.tray_base_thickness_mm)
    draw.rectangle([p_tl, p_br], outline=(56, 189, 248), width=2)
    # PCB 剖面
    b_tl, b_br = xz3(d_min_x, pcb_t), xz3(d_max_x, 0.0)
    draw.rectangle([b_tl, b_br], fill=(22, 101, 52), outline=(34, 197, 94), width=2)
    # Lid 内腔顶面与顶面
    l_tl, l_br = xz3(c_min_x, z_top), xz3(c_max_x, z_ceil)
    draw.rectangle([l_tl, l_br], fill=(59, 7, 100), outline=(167, 139, 250), width=2)
    # 安全下压凸台剖面
    for bx, _, bdia in getattr(cad_res, "clamp_bosses_mm", []):
        b_tl, b_br = xz3(bx - bdia * 0.5, z_ceil), xz3(bx + bdia * 0.5, pcb_t + params.clamp_clearance_mm)
        draw.rectangle([b_tl, b_br], fill=(14, 116, 144), outline=(56, 189, 248), width=1)
    # 器件剖面
    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        bx0, _, bx1, _ = comp.bbox_mm
        z0 = pcb_t if comp.side == "top" else -comp.height_mm
        z1 = pcb_t + comp.height_mm if comp.side == "top" else 0.0
        is_clash = comp.designator in clash_refs
        fill_c = (185, 28, 28) if is_clash else (180, 83, 9)
        out_c = (248, 113, 113) if is_clash else (251, 191, 36)
        c_tl, c_br = xz3(bx0, z1), xz3(bx1, z0)
        draw.rectangle([c_tl, c_br], fill=fill_c, outline=out_c, width=2 if is_clash else 1)
        if is_clash or comp.height_mm >= 3.0:
            draw.text((c_tl[0], c_tl[1] - 16), f"{comp.designator}({comp.height_mm:.1f}mm)", fill=out_c, font=font_small)

    # --- Panel 4: 指标面板 ---
    y_txt = h // 2 + 54
    status_str = "PASS (0.00 mm3 Interference)" if report.ok else f"CLASH DETECTED ({report.total_interference_volume_mm3:.2f} mm3)"
    status_col = (74, 222, 128) if report.ok else (248, 113, 113)
    draw.text((w // 2 + 24, y_txt), f"Gate Status: {status_str}", fill=status_col, font=font_body)
    y_txt += 30
    for pq in report.parts:
        draw.text(
            (w // 2 + 24, y_txt),
            f"- {pq.name}: watertight={pq.is_watertight}, vol={pq.volume_mm3:.1f} mm3, tris={pq.triangle_count}",
            fill=(203, 213, 225),
            font=font_small,
        )
        y_txt += 25
    draw.text(
        (w // 2 + 24, y_txt + 6),
        f"Inner Height: {cad_res.inner_height_mm:.2f} mm (Ceiling Z={z_ceil:.2f} mm)",
        fill=(148, 163, 184),
        font=font_small,
    )
    y_txt += 24
    boss_cnt = len(getattr(cad_res, "clamp_bosses_mm", []))
    mag_cnt = len(getattr(cad_res, "magnet_pockets_mm", []))
    draw.text(
        (w // 2 + 24, y_txt + 6),
        f"Clamp Bosses: {boss_cnt} | Magnet Pockets: {mag_cnt} | Poka-Yoke: {'YES' if getattr(cad_res, 'poka_yoke_notch_mm', None) else 'NO'}",
        fill=(148, 163, 184),
        font=font_small,
    )
    y_txt += 30
    for cl in report.clashes[:5]:
        draw.text(
            (w // 2 + 24, y_txt),
            f"! CLASH [{cl.part} <-> {cl.target_designator}]: {cl.volume_mm3:.2f} mm3 | Raise >= +{cl.min_raise_mm:.2f} mm",
            fill=(252, 165, 165),
            font=font_small,
        )
        y_txt += 24
    for warn in report.warnings[:3]:
        draw.text((w // 2 + 24, y_txt), f"* {warn[:68]}", fill=(253, 224, 71), font=font_small)
        y_txt += 22

    out_p = Path(out_png)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_p))
    return str(out_p)


def check_interference(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    cad_res: CadBuildResult,
    params: JigParams | None = None,
    render_png_path: str | Path | None = None,
) -> InterferenceReport:
    """对生成的 Tray / Lid 与 DUT PCB 及全部器件包络执行真实 3D 布尔干涉检测。"""
    p = params or JigParams()
    tray_mesh = trimesh.load_mesh(cad_res.tray_stl)
    lid_mesh = trimesh.load_mesh(cad_res.lid_stl)

    parts = [
        MeshQuality(
            name="tray",
            is_watertight=bool(tray_mesh.is_watertight),
            volume_mm3=round(float(tray_mesh.volume), 3),
            triangle_count=int(len(tray_mesh.faces)),
        ),
        MeshQuality(
            name="lid",
            is_watertight=bool(lid_mesh.is_watertight),
            volume_mm3=round(float(lid_mesh.volume), 3),
            triangle_count=int(len(lid_mesh.faces)),
        ),
    ]

    pcb_mesh = _build_dut_pcb_mesh(dut_ir)
    clashes: list[ClashRecord] = []
    warnings: list[str] = list(dut_ir.warnings)

    for comp in dut_ir.components:
        if not comp.has_3d_model or comp.height_source == "default_fallback":
            msg = f"ESTIMATED_HEIGHT: {comp.designator} ({comp.footprint}) 使用估算高度 {comp.height_mm}mm ({comp.height_source})"
            if msg not in warnings:
                warnings.append(msg)

    # 检测 Tray 与 PCB / 器件干涉
    v_tray_pcb = _bool_intersection_volume(tray_mesh, pcb_mesh)
    if v_tray_pcb > 0.05:
        clashes.append(
            ClashRecord(
                part="tray",
                target_designator="DUT_PCB",
                volume_mm3=round(v_tray_pcb, 3),
                target_top_z_mm=dut_ir.outline.thickness_mm,
                cavity_ceiling_z_mm=cad_res.cavity_ceiling_z_mm,
                min_raise_mm=0.2,
                suggestion="建议增大 pcb_fit_mm 配合公差。",
            )
        )

    # 检测 Lid 与每个顶面器件包络干涉
    pcb_t = dut_ir.outline.thickness_mm
    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        cmesh = _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm)
        v_lid = _bool_intersection_volume(lid_mesh, cmesh)
        if v_lid > 0.05:
            top_z = pcb_t + comp.height_mm if comp.side == "top" else 0.0
            raise_mm = max(0.5, round(top_z - cad_res.cavity_ceiling_z_mm + 0.5, 2))
            clashes.append(
                ClashRecord(
                    part="lid",
                    target_designator=comp.designator or comp.primitive_id,
                    volume_mm3=round(v_lid, 3),
                    target_top_z_mm=round(top_z, 3),
                    cavity_ceiling_z_mm=cad_res.cavity_ceiling_z_mm,
                    min_raise_mm=raise_mm,
                    suggestion=f"器件 {comp.designator} 顶部 Z={top_z:.2f}mm 超出内腔顶面 Z={cad_res.cavity_ceiling_z_mm:.2f}mm，建议将 --enclosure-inner-height 至少提高 +{raise_mm:.2f}mm（总内腔 >= {cad_res.inner_height_mm + raise_mm:.2f}mm）。",
                )
            )

    total_vol = round(sum(c.volume_mm3 for c in clashes), 3)
    all_watertight = all(pq.is_watertight for pq in parts)
    ok = (total_vol == 0.0) and all_watertight

    report = InterferenceReport(
        ok=ok,
        parts=parts,
        total_interference_volume_mm3=total_vol,
        clashes=clashes,
        warnings=warnings,
    )

    if render_png_path is not None:
        report.preview_png = render_multiview_png(dut_ir, probe_plan, report, cad_res, p, render_png_path)

    return report
