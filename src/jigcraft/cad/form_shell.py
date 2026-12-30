"""参数化异形外壳（机器人/掌机/圆饼摆件）与翻模总控编排、3D 干涉门禁及着色渲染器。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import build123d as bd
import numpy as np
import trimesh
from build123d import (
    Align,
    BuildLine,
    BuildPart,
    BuildSketch,
    Compound,
    Cylinder,
    Locations,
    Mode,
    Plane,
    Polyline,
    Rectangle,
    RectangleRounded,
    Sphere,
    export_step,
    export_stl,
    extrude,
    make_face,
)
from PIL import Image, ImageDraw, ImageFont

from jigcraft.cad.custom_recipe import CustomShellRecipe
from jigcraft.cad.dfam import optimize_print_orientation
from jigcraft.cad.draft_analysis import analyze_mesh_draft, render_draft_heatmap_png
from jigcraft.cad.form_verify import verify_form_result
from jigcraft.cad.interference import (
    ClashRecord,
    MeshQuality,
    _bool_intersection_volume,
    _build_component_mesh,
    _build_dut_pcb_mesh,
)
from jigcraft.cad.mold_engine import (
    FastenerSpec,
    FormShellParams,
    FormShellResult,
    PcbFeatureSummary,
    build_mesh_enclosure,
    build_two_part_mold,
    extract_pcb_features,
)
from jigcraft.ir.models import DutIR

__all__ = [
    "FormShellParams",
    "FormShellResult",
    "build_parametric_form_shell",
    "generate_form_enclosure",
    "render_form_preview_png",
    "verify_form_interference",
]


def _load_fonts() -> tuple[Any, Any, Any, Any]:
    try:
        return (
            ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 22),
            ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 16),
            ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 15),
            ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 13),
        )
    except Exception:
        f = ImageFont.load_default()
        return f, f, f, f


def _clean_pts(coords: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = list(coords)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    cleaned: list[tuple[float, float]] = [pts[0]]
    for x, y in pts[1:]:
        px, py = cleaned[-1]
        if abs(x - px) > 1e-6 or abs(y - py) > 1e-6:
            cleaned.append((x, y))
    return cleaned


def _extrude_poly(pts: list[tuple[float, float]], z_bot: float, z_top: float) -> bd.Part:
    cleaned = _clean_pts(pts)
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(z_bot)):
            with BuildLine():
                Polyline(*[bd.Vector(x, y, 0) for x, y in cleaned], close=True)
            make_face()
        extrude(amount=max(0.2, z_top - z_bot))
    return p.part


def _extrude_rect_rounded(
    cx: float, cy: float, w: float, h: float, radius: float, z_bot: float, z_top: float
) -> bd.Part:
    r = max(0.2, min(radius, min(w, h) * 0.45))
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(z_bot)):
            with Locations((cx, cy)):
                RectangleRounded(w, h, r)
        extrude(amount=max(0.2, z_top - z_bot))
    return p.part


def _extrude_rect(cx: float, cy: float, w: float, h: float, z_bot: float, z_top: float) -> bd.Part:
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(z_bot)):
            with Locations((cx, cy)):
                Rectangle(w, h)
        extrude(amount=max(0.2, z_top - z_bot))
    return p.part


def _build_keepout_part(dut_ir: DutIR, feat: PcbFeatureSummary, params: FormShellParams) -> bd.Part:
    """构建精确的 PCB 本体（支持内镂空 cutouts_mm）+ 双面器件包络避让实体。"""
    from jigcraft.cad.interference import board_shapely_polygon

    poly = board_shapely_polygon(dut_ir)
    fit_poly = poly.buffer(params.pcb_fit_mm)
    if hasattr(fit_poly, "geoms"):
        fit_poly = max(fit_poly.geoms, key=lambda g: g.area)
    pts = [(float(x), float(y)) for x, y in fit_poly.exterior.coords]

    with BuildPart() as kp:
        kp.part = _extrude_poly(pts, -0.15, feat.thickness_mm + 0.15)
        for comp in dut_ir.components:
            if comp.bbox_mm is None:
                continue
            bx0, by0, bx1, by1 = comp.bbox_mm
            sx = max(0.4, (bx1 - bx0) + 0.7)
            sy = max(0.4, (by1 - by0) + 0.7)
            cx = (bx0 + bx1) * 0.5
            cy = (by0 + by1) * 0.5
            if comp.side == "top":
                z0 = feat.thickness_mm - 0.1
                z1 = feat.thickness_mm + comp.height_mm + params.clearance_mm
            else:
                z0 = -(comp.height_mm + params.clearance_mm)
                z1 = 0.1
            with Locations((cx, cy, z0)):
                bd.Box(
                    sx,
                    sy,
                    max(0.3, z1 - z0),
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.ADD,
                )
    return kp.part


def _build_port_tunnel_parts(feat: PcbFeatureSummary, span_xy: float) -> list[bd.Part]:
    tunnels: list[bd.Part] = []
    for port in feat.ports:
        px, py = port.center_xy
        nx, ny = port.outward_normal
        ang = math.degrees(math.atan2(ny, nx))
        pz0 = port.z_bot_mm
        pz1 = port.z_top_mm
        th = max(2.4, pz1 - pz0)
        with BuildPart() as t:
            with BuildSketch(Plane.XY.offset(pz0)):
                with Locations((px, py)):
                    with Locations((0.0, 0.0)):
                        Rectangle(span_xy, port.width_mm)
            extrude(amount=th)
        # 绕 (px, py) 旋转使隧道仅朝 outward_normal 向外延伸（内缩 2.5mm 保证贯穿外壳内壁）
        in_depth = max(2.5, port.setback_mm + 1.5)
        part = t.part.translate(bd.Vector(-px, -py, 0)).translate(
            bd.Vector(span_xy * 0.5 - in_depth, 0, 0)
        )
        part = part.rotate(bd.Axis.Z, ang).translate(bd.Vector(px, py, 0))
        tunnels.append(part)
    return tunnels


def _rects_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    return not (
        a[2] + pad <= b[0]
        or b[2] + pad <= a[0]
        or a[3] + pad <= b[1]
        or b[3] + pad <= a[1]
    )


def _add_button_nub(top_part: bd.Part, sf: Any, z_ceil: float, clearance_mm: float) -> bd.Part:
    nub_z0 = sf.z_top_mm + clearance_mm + 0.15
    if z_ceil - nub_z0 > 0.25:
        with BuildPart() as nub:
            with Locations((sf.x_mm, sf.y_mm, nub_z0)):
                Cylinder(
                    radius=1.4,
                    height=(z_ceil - nub_z0) + 0.4,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                )
        return top_part + nub.part
    return top_part


def _cut_semantic_buttons(
    top_part: bd.Part,
    buttons: list[Any],
    obstacles: list[tuple[float, float, float, float]],
    z_ceil: float,
    top_cut_z_hi: float,
    clearance_mm: float,
) -> bd.Part:
    """切割语义轻触按键槽，对相邻/冲突按键进行镜像双悬臂或合并开窗保护。"""
    if not buttons:
        return top_part

    slot_w = 0.8
    min_web = 1.0
    z_lo = z_ceil - 0.3

    dims: list[tuple[float, float]] = []
    bboxes: list[tuple[float, float, float, float]] = []
    for sf in buttons:
        bw = max(4.2, sf.width_mm + 0.8)
        bh = max(4.2, sf.height_mm + 0.8)
        dims.append((bw, bh))
        half_sw = slot_w * 0.5
        bboxes.append(
            (
                sf.x_mm - bw * 0.5 - half_sw,
                sf.y_mm - bh * 0.5 - half_sw,
                sf.x_mm + bw * 0.5 + half_sw,
                sf.y_mm + bh * 0.5 + half_sw,
            )
        )

    # 按扩张包络做连通分量聚类
    n = len(buttons)
    visited = [False] * n
    clusters: list[list[int]] = []
    for i in range(n):
        if visited[i]:
            continue
        comp: list[int] = []
        stack = [i]
        visited[i] = True
        while stack:
            u = stack.pop()
            comp.append(u)
            for v in range(n):
                if not visited[v] and _rects_overlap(bboxes[u], bboxes[v], pad=min_web):
                    visited[v] = True
                    stack.append(v)
        clusters.append(comp)

    for comp in clusters:
        obs_hit = any(
            _rects_overlap(bboxes[i], obs, pad=0.8)
            for i in comp
            for obs in obstacles
        )
        if len(comp) == 1 and not obs_hit:
            idx = comp[0]
            sf = buttons[idx]
            bw, bh = dims[idx]
            # 切左、右、下三条边，保留 +Y 悬臂铰链桥
            top_part = top_part - _extrude_rect(sf.x_mm - bw * 0.5, sf.y_mm, slot_w, bh, z_lo, top_cut_z_hi)
            top_part = top_part - _extrude_rect(sf.x_mm + bw * 0.5, sf.y_mm, slot_w, bh, z_lo, top_cut_z_hi)
            top_part = top_part - _extrude_rect(sf.x_mm, sf.y_mm - bh * 0.5, bw + slot_w, slot_w, z_lo, top_cut_z_hi)
            top_part = _add_button_nub(top_part, sf, z_ceil, clearance_mm)
            continue

        if len(comp) == 2 and not obs_hit:
            i0, i1 = comp[0], comp[1]
            b0, b1 = buttons[i0], buttons[i1]
            dx = abs(b0.x_mm - b1.x_mm)
            dy = abs(b0.y_mm - b1.y_mm)
            if dx <= 1.5 and dy >= 3.0:
                # 纵向背向镜像双悬臂：b_high 保留 +Y 铰链，b_low 保留 -Y 铰链
                low_i, high_i = (i0, i1) if b0.y_mm <= b1.y_mm else (i1, i0)
                b_low, b_high = buttons[low_i], buttons[high_i]
                bw_l, bh_l = dims[low_i]
                bw_h, bh_h = dims[high_i]
                x_mid = 0.5 * (b_low.x_mm + b_high.x_mm)
                bw_m = max(bw_l, bw_h)
                y_lo = b_low.y_mm - bh_l * 0.5
                y_hi = b_high.y_mm + bh_h * 0.5
                y_mid = 0.5 * (b_low.y_mm + b_high.y_mm)
                span_y = y_hi - y_lo
                cy_span = 0.5 * (y_lo + y_hi)
                top_part = top_part - _extrude_rect(x_mid - bw_m * 0.5, cy_span, slot_w, span_y, z_lo, top_cut_z_hi)
                top_part = top_part - _extrude_rect(x_mid + bw_m * 0.5, cy_span, slot_w, span_y, z_lo, top_cut_z_hi)
                top_part = top_part - _extrude_rect(x_mid, y_mid, bw_m + slot_w, slot_w, z_lo, top_cut_z_hi)
                top_part = _add_button_nub(top_part, b_low, z_ceil, clearance_mm)
                top_part = _add_button_nub(top_part, b_high, z_ceil, clearance_mm)
                continue
            if dy <= 1.5 and dx >= 3.0:
                # 横向左右镜像双悬臂：b_left 保留 -X 铰链，b_right 保留 +X 铰链
                left_i, right_i = (i0, i1) if b0.x_mm <= b1.x_mm else (i1, i0)
                b_left, b_right = buttons[left_i], buttons[right_i]
                bw_l, bh_l = dims[left_i]
                bw_r, bh_r = dims[right_i]
                y_mid = 0.5 * (b_left.y_mm + b_right.y_mm)
                bh_m = max(bh_l, bh_r)
                x_lo = b_left.x_mm - bw_l * 0.5
                x_hi = b_right.x_mm + bw_r * 0.5
                x_mid = 0.5 * (b_left.x_mm + b_right.x_mm)
                span_x = x_hi - x_lo
                cx_span = 0.5 * (x_lo + x_hi)
                top_part = top_part - _extrude_rect(cx_span, y_mid - bh_m * 0.5, span_x, slot_w, z_lo, top_cut_z_hi)
                top_part = top_part - _extrude_rect(cx_span, y_mid + bh_m * 0.5, span_x, slot_w, z_lo, top_cut_z_hi)
                top_part = top_part - _extrude_rect(x_mid, y_mid, slot_w, bh_m + slot_w, z_lo, top_cut_z_hi)
                top_part = _add_button_nub(top_part, b_left, z_ceil, clearance_mm)
                top_part = _add_button_nub(top_part, b_right, z_ceil, clearance_mm)
                continue

        # 3+ 紧簇、过近对角或与视窗冲突：合并为单一圆角矩形通孔避免产生悬空岛
        ux0 = min(bboxes[i][0] for i in comp)
        uy0 = min(bboxes[i][1] for i in comp)
        ux1 = max(bboxes[i][2] for i in comp)
        uy1 = max(bboxes[i][3] for i in comp)
        top_part = top_part - _extrude_rect_rounded(
            0.5 * (ux0 + ux1),
            0.5 * (uy0 + uy1),
            max(2.4, ux1 - ux0),
            max(2.4, uy1 - uy0),
            0.8,
            z_lo,
            top_cut_z_hi,
        )

    return top_part


def build_parametric_form_shell(
    dut_ir: DutIR,
    output_dir: str | Path,
    params: FormShellParams,
    custom_outer_solid: bd.Part | None = None,
) -> FormShellResult:
    """使用 build123d 生成真 B-Rep 参数化造型外壳 (robot / handheld / puck / custom / codegen_graft)。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from jigcraft.cad.port_overmold import build_port_overmold_recess_parts
    from jigcraft.cad.print_profile import resolve_print_settings
    from jigcraft.cad.threemf_plate import export_print_plate_3mf

    p_settings = resolve_print_settings(
        params.print_profile,
        float(params.wall_thickness_mm),
        float(params.clearance_mm),
        float(params.pcb_fit_mm),
    )
    eff_clearance = float(p_settings["clearance_mm"])
    eff_pcb_fit = float(p_settings["pcb_fit_mm"])
    hole_comp_r = float(p_settings["hole_comp_r_mm"])
    snap_tol = float(p_settings["snap_tol_mm"])
    overmold_clr = float(p_settings["overmold_clearance_mm"])

    feat = extract_pcb_features(dut_ir)
    cx, cy = feat.cx, feat.cy
    d_min_x, d_min_y, d_max_x, d_max_y = feat.bbox_mm
    pcb_t = feat.thickness_mm
    wall = max(1.6, float(p_settings["wall_mm"]))
    bot_clear = max(1.0, feat.max_bot_h_mm + eff_clearance)
    top_clear = max(2.6, feat.max_top_h_mm + eff_clearance)

    margin = max(7.2, wall + 4.8)
    body_w = feat.width_mm + 2.0 * margin
    body_h = feat.height_mm + 2.0 * margin

    z_bot = -(bot_clear + max(2.0, wall))
    z_split = pcb_t
    z_ceil = pcb_t + top_clear
    z_top = z_ceil + max(2.6, wall + 0.6)

    style = params.style
    is_graft = custom_outer_solid is not None
    recipe = params.custom_recipe or CustomShellRecipe()
    if style == "custom" and not is_graft:
        margin = max(7.2, wall + 4.8) + max(0.0, float(recipe.extra_margin_mm))
        body_w = feat.width_mm + 2.0 * margin
        body_h = feat.height_mm + 2.0 * margin

    z_top_eff = z_top
    corner_holes: list[tuple[float, float]] = [
        (round(cx - body_w * 0.5 + 3.4, 3), round(cy - body_h * 0.5 + 3.4, 3)),
        (round(cx + body_w * 0.5 - 3.4, 3), round(cy - body_h * 0.5 + 3.4, 3)),
        (round(cx + body_w * 0.5 - 3.4, 3), round(cy + body_h * 0.5 - 3.4, 3)),
        (round(cx - body_w * 0.5 + 3.4, 3), round(cy + body_h * 0.5 - 3.4, 3)),
    ]

    if is_graft:
        outer_master = custom_outer_solid
        obbox = outer_master.bounding_box()
        odx = obbox.max.X - obbox.min.X
        ody = obbox.max.Y - obbox.min.Y
        odz = obbox.max.Z - obbox.min.Z
        z_bot = float(obbox.min.Z)
        z_top = float(obbox.max.Z)
        z_top_eff = float(obbox.max.Z)
        hx_span = max(0.0, min(body_w, odx) * 0.5 - 3.4)
        hy_span = max(0.0, min(body_h, ody) * 0.5 - 3.4)
        cand_holes: list[tuple[float, float]] = [
            (round(cx - hx_span, 3), round(cy - hy_span, 3)),
            (round(cx + hx_span, 3), round(cy - hy_span, 3)),
            (round(cx + hx_span, 3), round(cy + hy_span, 3)),
            (round(cx - hx_span, 3), round(cy + hy_span, 3)),
        ]
        safe_holes: list[tuple[float, float]] = []
        for hx, hy in cand_holes:
            outside_pcb = (
                hx < d_min_x - 2.0
                or hx > d_max_x + 2.0
                or hy < d_min_y - 2.0
                or hy > d_max_y + 2.0
            )
            inside_outer = (
                obbox.min.X + 2.2 <= hx <= obbox.max.X - 2.2
                and obbox.min.Y + 2.2 <= hy <= obbox.max.Y - 2.2
            )
            if outside_pcb and inside_outer:
                safe_holes.append((hx, hy))
        corner_holes = safe_holes
    else:
        with BuildPart() as outer_bp:
            if style == "robot":
                outer_bp.part = _extrude_rect_rounded(cx, cy, body_w, body_h, 6.5, z_bot, z_top)
                # 两侧耳机/耳罩凸起（略高于分型面并跨接上下壳，后续与分型面切分自然成上下两半）
                ear_w = 5.5
                ear_h = min(16.0, body_h * 0.36)
                ear_z0 = z_bot + 1.5
                ear_z1 = z_top - 1.5
                for sx in (-1.0, 1.0):
                    ex = cx + sx * (body_w * 0.5 + ear_w * 0.5 - 1.5)
                    outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                        ex, cy, ear_w + 2.0, ear_h, 2.2, ear_z0, ear_z1
                    )

                # 顶部双天线（置于上壳 z_split+0.3 .. z_top-0.6，圆柱端头免球面切线缝隙）
                ant_z0 = z_split
                ant_z1 = z_top + 1.2
                ant_h = max(2.0, ant_z1 - ant_z0)
                ant_len = 8.0
                for sx in (-1.0, 1.0):
                    ax = cx + sx * min(13.0, body_w * 0.24)
                    ay_base = cy + body_h * 0.5 - 2.0
                    outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                        ax, ay_base + ant_len * 0.5, 3.2, ant_len, 1.2, ant_z0, ant_z1
                    )
                    with BuildPart() as tip:
                        with Locations((ax, ay_base + ant_len, ant_z0)):
                            Cylinder(
                                radius=2.8,
                                height=ant_h,
                                align=(Align.CENTER, Align.CENTER, Align.MIN),
                            )
                    outer_bp.part = outer_bp.part + tip.part

                # 底部双短脚（置于下壳 z_bot .. z_split-0.3，避开底边接口中心区域）
                foot_z0 = z_bot
                foot_z1 = max(z_bot + 3.0, z_split)
                foot_len = 6.0
                for sx in (-1.0, 1.0):
                    fx = cx + sx * max(11.0, body_w * 0.26)
                    fy = cy - body_h * 0.5 - foot_len * 0.5 + 1.5
                    outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                        fx, fy, 9.5, foot_len + 2.0, 2.2, foot_z0, foot_z1
                    )

            elif style == "handheld":
                outer_bp.part = _extrude_rect_rounded(cx, cy, body_w, body_h, 5.0, z_bot, z_top)
                grip_w = 13.0
                grip_h = body_h + 6.0
                for sx in (-1.0, 1.0):
                    gx = cx + sx * (body_w * 0.5 + grip_w * 0.5 - 3.0)
                    outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                        gx, cy - 1.5, grip_w + 4.0, grip_h, 7.5, z_bot + 0.5, z_top - 0.5
                    )

            elif style == "custom":
                bshape = recipe.body_shape
                if bshape == "circle":
                    pcb_diag_r = math.hypot(feat.width_mm, feat.height_mm) * 0.5
                    rad = max(max(body_w, body_h) * 0.5 + 2.0, pcb_diag_r + max(wall + 4.8, 7.0))
                    with Locations((cx, cy, z_bot)):
                        Cylinder(
                            radius=rad,
                            height=z_top - z_bot,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.ADD,
                        )
                    hole_r = rad - 3.4
                    corner_holes = [
                        (
                            round(cx + hole_r * math.cos(math.radians(a)), 3),
                            round(cy + hole_r * math.sin(math.radians(a)), 3),
                        )
                        for a in (45.0, 135.0, 225.0, 315.0)
                    ]
                elif bshape == "capsule":
                    cap_w = max(body_w + body_h * 0.35, body_w + 12.0)
                    cap_r = min(cap_w, body_h) * 0.46
                    outer_bp.part = _extrude_rect_rounded(cx, cy, cap_w, body_h, cap_r, z_bot, z_top)
                    hx_off = max(feat.width_mm * 0.5 + 2.8, cap_w * 0.5 - cap_r * 0.55 - 1.5)
                    hx_off = min(hx_off, cap_w * 0.5 - 4.2)
                    hy_off = min(body_h * 0.5 - 3.8, max(feat.height_mm * 0.5 + 2.2, body_h * 0.5 - 4.8))
                    corner_holes = [
                        (round(cx - hx_off, 3), round(cy - hy_off, 3)),
                        (round(cx + hx_off, 3), round(cy - hy_off, 3)),
                        (round(cx + hx_off, 3), round(cy + hy_off, 3)),
                        (round(cx - hx_off, 3), round(cy + hy_off, 3)),
                    ]
                elif bshape == "octagon":
                    cham = max(5.0, min(body_w, body_h) * 0.20)
                    ow, oh = body_w + 4.0, body_h + 4.0
                    x0, x1 = cx - ow * 0.5, cx + ow * 0.5
                    y0, y1 = cy - oh * 0.5, cy + oh * 0.5
                    oct_pts = [
                        (x0 + cham, y0), (x1 - cham, y0),
                        (x1, y0 + cham), (x1, y1 - cham),
                        (x1 - cham, y1), (x0 + cham, y1),
                        (x0, y1 - cham), (x0, y0 + cham),
                    ]
                    outer_bp.part = _extrude_poly(oct_pts, z_bot, z_top)
                    in_dx = ow * 0.5 - cham * 0.5 - 2.6
                    in_dy = oh * 0.5 - cham * 0.5 - 2.6
                    corner_holes = [
                        (round(cx - in_dx, 3), round(cy - in_dy, 3)),
                        (round(cx + in_dx, 3), round(cy - in_dy, 3)),
                        (round(cx + in_dx, 3), round(cy + in_dy, 3)),
                        (round(cx - in_dx, 3), round(cy + in_dy, 3)),
                    ]
                elif bshape == "sloped_console":
                    slope = max(6.0, min(35.0, float(recipe.slope_deg or 18.0)))
                    extra_h = min(14.0, body_h * math.tan(math.radians(slope)))
                    z_top_eff = z_top + extra_h
                    outer_bp.part = _extrude_rect_rounded(
                        cx, cy, body_w, body_h, min(recipe.corner_radius_mm, min(body_w, body_h) * 0.35), z_bot, z_top_eff
                    )
                    # 通过侧剖面多边形沿 X 轴挤出并做交集，精确削出无残留的前低后高斜面
                    x_cut0 = cx - body_w * 0.5 - 20.0
                    y_front = cy - body_h * 0.5 - 4.0
                    y_back = cy + body_h * 0.5 + 4.0
                    z_low = z_bot - 10.0
                    z_front_top = z_top + 0.8
                    z_back_top = z_front_top + (y_back - y_front) * math.tan(math.radians(slope))
                    with BuildPart(mode=Mode.PRIVATE) as prism_bp:
                        with BuildSketch(Plane.YZ.offset(x_cut0)):
                            with BuildLine():
                                Polyline(
                                    (y_front, z_low),
                                    (y_back, z_low),
                                    (y_back, z_back_top),
                                    (y_front, z_front_top),
                                    close=True,
                                )
                            make_face()
                        extrude(amount=body_w + 40.0)
                    outer_bp.part = outer_bp.part & prism_bp.part
                else:  # rounded_rect
                    cr = max(0.5, min(float(recipe.corner_radius_mm), min(body_w, body_h) * 0.38))
                    outer_bp.part = _extrude_rect_rounded(cx, cy, body_w, body_h, cr, z_bot, z_top)

                orn = recipe.ornament
                if orn == "robot_ears":
                    ear_w = 5.0
                    ear_h = min(15.0, body_h * 0.34)
                    for sx in (-1.0, 1.0):
                        ex = cx + sx * (body_w * 0.5 + ear_w * 0.5 - 1.6)
                        outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                            ex, cy, ear_w + 2.0, ear_h, 2.0, z_bot + 1.2, z_top - 1.2
                        )
                    ant_len = 7.5
                    for sx in (-1.0, 1.0):
                        ax = cx + sx * min(13.0, body_w * 0.24)
                        ay_base = cy + body_h * 0.5 - 2.0
                        outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                            ax, ay_base + ant_len * 0.5, 3.2, ant_len, 1.2, z_split, z_top + 0.8
                        )
                        with BuildPart(mode=Mode.PRIVATE) as tip:
                            with Locations((ax, ay_base + ant_len, z_split)):
                                Cylinder(radius=2.6, height=max(2.0, z_top + 0.8 - z_split), align=(Align.CENTER, Align.CENTER, Align.MIN))
                        outer_bp.part = outer_bp.part + tip.part
                elif orn == "cat_ears":
                    ear_base_y = cy + body_h * 0.5 - 2.8
                    ear_h = 9.5
                    ear_half_w = 6.0
                    for sx in (-1.0, 1.0):
                        ecx = cx + sx * min(14.0, body_w * 0.26)
                        tri = [
                            (ecx - ear_half_w, ear_base_y),
                            (ecx + ear_half_w, ear_base_y),
                            (ecx + sx * 1.0, ear_base_y + ear_h),
                        ]
                        outer_bp.part = outer_bp.part + _extrude_poly(tri, z_split, z_top - 0.6)
                elif orn == "handheld_grips":
                    grip_w = 12.0
                    grip_h = body_h + 4.0
                    for sx in (-1.0, 1.0):
                        gx = cx + sx * (body_w * 0.5 + grip_w * 0.5 - 3.0)
                        outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                            gx, cy - 1.0, grip_w + 4.0, grip_h, 7.0, z_bot + 0.5, z_top - 0.5
                        )
                elif orn == "ribbed_sides":
                    for sx in (-1.0, 1.0):
                        rx = cx + sx * (body_w * 0.5 + 0.4)
                        for dy in (-body_h * 0.22, 0.0, body_h * 0.22):
                            outer_bp.part = outer_bp.part + _extrude_rect_rounded(
                                rx, cy + dy, 2.2, 3.0, 0.6, z_bot + 1.0, z_top - 1.0
                            )

                mf_kind = recipe.mount_feature
                if mf_kind == "wall_ears":
                    ear_z1 = min(z_split, z_bot + 3.8)
                    for sx in (-1.0, 1.0):
                        ex = cx + sx * (body_w * 0.5 + 4.8)
                        ear = _extrude_rect_rounded(ex, cy, 12.0, 14.0, 3.0, z_bot, ear_z1)
                        with BuildPart(mode=Mode.PRIVATE) as mh:
                            with Locations((cx + sx * (body_w * 0.5 + 6.2), cy, z_bot - 1.0)):
                                Cylinder(radius=2.1, height=(ear_z1 - z_bot) + 2.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
                        outer_bp.part = outer_bp.part + ear - mh.part
                elif mf_kind == "lanyard_loop":
                    lx = cx + min(body_w * 0.28, 16.0)
                    ly = cy + body_h * 0.5 + 3.8
                    loop_z1 = min(z_split, z_bot + 3.8)
                    ear = _extrude_rect_rounded(lx, ly, 10.0, 10.0, 3.8, z_bot, loop_z1)
                    with BuildPart(mode=Mode.PRIVATE) as lh:
                        with Locations((lx, ly + 1.3, z_bot - 1.0)):
                            Cylinder(radius=2.3, height=(loop_z1 - z_bot) + 2.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
                    outer_bp.part = outer_bp.part + ear - lh.part
                elif mf_kind == "desk_feet":
                    fx_off = max(8.0, body_w * 0.34)
                    fy_off = max(6.0, body_h * 0.32)
                    for sx in (-1.0, 1.0):
                        for sy in (-1.0, 1.0):
                            with BuildPart(mode=Mode.PRIVATE) as ft:
                                with Locations((cx + sx * fx_off, cy + sy * fy_off, z_bot - 2.0)):
                                    Cylinder(radius=3.5, height=2.3, align=(Align.CENTER, Align.CENTER, Align.MIN))
                            outer_bp.part = outer_bp.part + ft.part

            else:  # puck
                pcb_diag_r = math.hypot(feat.width_mm, feat.height_mm) * 0.5
                rad = max(max(body_w, body_h) * 0.5 + 2.0, pcb_diag_r + max(wall + 4.8, 7.0))
                aspect = max(body_w, body_h) / max(1.0, min(body_w, body_h))
                if aspect <= 1.25:
                    with Locations((cx, cy, z_bot)):
                        Cylinder(
                            radius=rad,
                            height=z_top - z_bot,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.ADD,
                        )
                    hole_r = rad - 3.4
                    corner_holes = [
                        (
                            round(cx + hole_r * math.cos(math.radians(a)), 3),
                            round(cy + hole_r * math.sin(math.radians(a)), 3),
                        )
                        for a in (45.0, 135.0, 225.0, 315.0)
                    ]
                else:
                    outer_bp.part = _extrude_rect_rounded(
                        cx, cy, body_w + 4.0, body_h + 4.0, min(12.0, min(body_w, body_h) * 0.30), z_bot, z_top
                    )
                # 顶部台阶装饰环
                with Locations((cx, cy, z_top - 0.1)):
                    Cylinder(
                        radius=max(10.0, min(body_w, body_h) * 0.42),
                        height=1.2,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                        mode=Mode.ADD,
                    )

        outer_master = outer_bp.part
        obbox = outer_master.bounding_box()
        odx = obbox.max.X - obbox.min.X
        ody = obbox.max.Y - obbox.min.Y
        odz = obbox.max.Z - obbox.min.Z

    outer_master_stl = out_dir / "outer_master.stl"
    export_stl(outer_master, str(outer_master_stl), tolerance=0.015, angular_tolerance=0.1)

    # 上下壳分型切分
    cut_span = max(odx, ody) + 40.0
    cut_z = odz + 40.0
    bot_box = _extrude_rect(cx, cy, cut_span, cut_span, obbox.min.Z - 10.0, z_split)
    top_box = _extrude_rect(cx, cy, cut_span, cut_span, z_split, obbox.max.Z + 10.0)

    bot_part = outer_master & bot_box
    top_part = outer_master & top_box

    # 内腔掏空（按 PCB 外扩 0.4mm，上下留出壁厚，底壳留出四角限位台阶）
    cav_w = feat.width_mm + 2.0 * params.pcb_fit_mm + 0.8
    cav_h = feat.height_mm + 2.0 * params.pcb_fit_mm + 0.8
    bot_cav_z0 = -bot_clear
    if z_split - bot_cav_z0 > 0.5:
        # 挖空底面器件避让槽（内缩 3mm 给 PCB 边缘留支撑台肩）
        pocket_w = max(8.0, feat.width_mm - 5.0)
        pocket_h = max(8.0, feat.height_mm - 5.0)
        bot_part = bot_part - _extrude_rect_rounded(cx, cy, pocket_w, pocket_h, 2.0, bot_cav_z0, z_split + 0.2)

    top_part = top_part - _extrude_rect_rounded(cx, cy, cav_w, cav_h, 2.0, z_split - 0.2, z_ceil)

    # 减去精确 PCB + 全器件避让实体
    keepout = _build_keepout_part(
        dut_ir,
        feat,
        params.model_copy(update={"clearance_mm": eff_clearance, "pcb_fit_mm": eff_pcb_fit}),
    )
    bot_part = bot_part - keepout
    top_part = top_part - keepout

    # 造型表面特征雕刻（仅作用于上盖最外层 0.8~1.2mm，绝不打穿内腔）
    if is_graft:
        pass
    elif style == "robot":
        visor_w = max(14.0, feat.width_mm * 0.72)
        visor_h = max(10.0, feat.height_mm * 0.66)
        # 浅凹面罩框 + 双眼凹坑 + 微笑槽
        top_part = top_part - _extrude_rect_rounded(cx, cy, visor_w, visor_h, 3.0, z_top - 0.7, z_top + 0.2)
        eye_dx = max(5.5, visor_w * 0.24)
        eye_y = cy + visor_h * 0.14
        for sx in (-1.0, 1.0):
            with BuildPart() as eye:
                with Locations((cx + sx * eye_dx, eye_y, z_top - 1.3)):
                    Cylinder(radius=2.6, height=1.6, align=(Align.CENTER, Align.CENTER, Align.MIN))
            top_part = top_part - eye.part
        top_part = top_part - _extrude_rect_rounded(
            cx, cy - visor_h * 0.20, max(6.0, visor_w * 0.34), 1.8, 0.8, z_top - 1.2, z_top + 0.2
        )
    elif style == "handheld":
        scr_w = max(16.0, feat.width_mm * 0.68)
        scr_h = max(12.0, feat.height_mm * 0.64)
        top_part = top_part - _extrude_rect_rounded(cx, cy, scr_w, scr_h, 2.0, z_top - 0.8, z_top + 0.2)
        # 左侧十字键 + 右侧 A/B 按键凹槽
        lx = cx - body_w * 0.5 - 3.5
        rx = cx + body_w * 0.5 + 3.5
        top_part = top_part - _extrude_rect(lx, cy, 8.0, 2.6, z_top - 1.0, z_top + 0.2)
        top_part = top_part - _extrude_rect(lx, cy, 2.6, 8.0, z_top - 1.0, z_top + 0.2)
        for dy in (-3.2, 3.2):
            with BuildPart() as btn:
                with Locations((rx, cy + dy, z_top - 1.0)):
                    Cylinder(radius=2.1, height=1.2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            top_part = top_part - btn.part
    elif style == "custom":
        for co in recipe.top_cutouts:
            tx = cx + float(co.offset_x_mm)
            ty = cy + float(co.offset_y_mm)
            cut_h = (z_top_eff - z_ceil) + 4.0
            if co.shape == "circle":
                with BuildPart() as cw_cut:
                    with Locations((tx, ty, z_ceil - 0.3)):
                        Cylinder(
                            radius=max(1.2, min(co.width_mm, co.height_mm) * 0.5),
                            height=cut_h,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                        )
                top_part = top_part - cw_cut.part
            else:
                top_part = top_part - _extrude_rect_rounded(
                    tx, ty, max(2.0, co.width_mm), max(2.0, co.height_mm), 0.9, z_ceil - 0.3, z_top_eff + 3.0
                )
        engrave = (recipe.top_engrave_text or "").strip()
        if engrave and recipe.body_shape != "sloped_console":
            try:
                fsize = min(6.5, max(3.6, (body_w * 0.55) / max(3, len(engrave))))
                ty_text = cy - body_h * 0.22 if recipe.top_cutouts else cy
                with BuildPart() as txt_bp:
                    with BuildSketch(Plane.XY.offset(z_top - 0.65)):
                        with Locations((cx, ty_text)):
                            bd.Text(engrave, font_size=fsize, font="Arial", align=(Align.CENTER, Align.CENTER))
                    extrude(amount=1.0)
                top_part = top_part - txt_bp.part
            except Exception:
                pass
    else:  # puck
        ring_r_out = max(10.0, min(body_w, body_h) * 0.34)
        ring_r_in = max(6.0, ring_r_out - 2.2)
        with BuildPart() as ring:
            with Locations((cx, cy, z_top + 0.4)):
                Cylinder(radius=ring_r_out, height=1.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with Locations((cx, cy, z_top + 0.3)):
                Cylinder(
                    radius=ring_r_in,
                    height=1.2,
                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                    mode=Mode.SUBTRACT,
                )
        top_part = top_part - ring.part

    # LED 导光通孔
    if params.led_windows and feat.leds:
        led_cut_h = max(z_top, z_top_eff) - z_ceil + 25.0
        for led in feat.leds:
            with BuildPart() as lw:
                with Locations((led.x_mm, led.y_mm, z_ceil - 0.3)):
                    Cylinder(
                        radius=led.radius_mm,
                        height=led_cut_h,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                    )
            top_part = top_part - lw.part

    # 语义开窗与悬臂按压键帽（display 视窗 / button U 型悬臂槽 + 下伸按压柱）
    if params.semantic_cutouts and feat.semantic_features:
        top_cut_z_hi = max(z_top, z_top_eff) + 12.0
        obstacles: list[tuple[float, float, float, float]] = []
        if style == "custom":
            for co in recipe.top_cutouts:
                tx = cx + float(co.offset_x_mm)
                ty = cy + float(co.offset_y_mm)
                hw = max(2.0, float(co.width_mm)) * 0.5
                hh = max(2.0, float(co.height_mm)) * 0.5
                obstacles.append((tx - hw, ty - hh, tx + hw, ty + hh))

        buttons: list[Any] = []
        for sf in feat.semantic_features:
            if sf.kind == "display":
                dw = sf.width_mm + 0.6
                dh = sf.height_mm + 0.6
                top_part = top_part - _extrude_rect_rounded(
                    sf.x_mm, sf.y_mm, dw, dh, 0.8, z_ceil - 0.3, top_cut_z_hi
                )
                obstacles.append((sf.x_mm - dw * 0.5, sf.y_mm - dh * 0.5, sf.x_mm + dw * 0.5, sf.y_mm + dh * 0.5))
            elif sf.kind == "button":
                buttons.append(sf)

        if buttons:
            top_part = _cut_semantic_buttons(
                top_part, buttons, obstacles, z_ceil, top_cut_z_hi, params.clearance_mm
            )

    # 顶部散热栅格（3 条平行圆角长槽）
    if params.vent_grille:
        vent_len = min(14.0, max(6.0, feat.width_mm * 0.35))
        vx, vy = cx, cy
        if any(
            abs(sf.x_mm - vx) < vent_len * 0.6 and abs(sf.y_mm - vy) < 6.0
            for sf in feat.semantic_features
        ):
            vy = cy + min(10.0, feat.height_mm * 0.28)
        for i in (-1, 0, 1):
            top_part = top_part - _extrude_rect_rounded(
                vx, vy + i * 3.6, vent_len, 1.6, 0.7, z_ceil - 0.3, max(z_top, z_top_eff) + 6.0
            )

    # v0.8.0 语义级器件避让：top_cutout (如立式排针顶开窗)、side_slot (如 FPC 边沿扁平出线槽)
    d_min_x, d_min_y, d_max_x, d_max_y = feat.bbox_mm
    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        ccx, ccy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
        cw, ch = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
        if comp.keepout_action == "top_cutout":
            try:
                top_part = top_part - _extrude_rect(
                    ccx, ccy, cw + 1.0, ch + 1.0, z_ceil - 0.5, max(z_top, z_top_eff) + 6.0
                )
            except Exception:
                pass
        elif comp.keepout_action == "side_slot":
            dists = {
                "left": (abs(bx0 - d_min_x), -1.0, 0.0),
                "right": (abs(d_max_x - bx1), 1.0, 0.0),
                "bottom": (abs(by0 - d_min_y), 0.0, -1.0),
                "top": (abs(d_max_y - by1), 0.0, 1.0),
            }
            _, nx, ny = min(dists.values(), key=lambda t: t[0])
            slot_h = max(2.2, float(comp.height_mm) + 0.8)
            slot_w = max(cw, ch) + 1.4
            ang = math.degrees(math.atan2(ny, nx))
            try:
                with BuildPart() as fpc_slot:
                    with Locations((ccx, ccy, feat.thickness_mm - 0.1)):
                        with Locations(Rotation(0, 0, ang)):
                            Box(
                                cut_span,
                                slot_w,
                                slot_h,
                                align=(Align.MIN, Align.CENTER, Align.MIN),
                                mode=Mode.ADD,
                            )
                top_part = top_part - fpc_slot.part
                bot_part = bot_part - fpc_slot.part
            except Exception:
                pass

    # 侧插接口开孔隧道（最后扣除，保证外部耳罩/装饰件绝不挡住 Type-C / 开关）
    for tunnel in _build_port_tunnel_parts(feat, cut_span):
        top_part = top_part - tunnel
        bot_part = bot_part - tunnel

    # v1.0 插头包胶（Overmold）阶梯凹槽避让
    overmold_ports: list[dict[str, Any]] = []
    if params.plug_overmold_recess and feat.ports:
        outer_bbox_xy = (
            float(obbox.min.X),
            float(obbox.min.Y),
            float(obbox.max.X),
            float(obbox.max.Y),
        )
        recess_parts, overmold_ports = build_port_overmold_recess_parts(
            feat,
            outer_bbox_xy,
            cut_span,
            extra_clearance_mm=overmold_clr,
        )
        for rc in recess_parts:
            top_part = top_part - rc
            bot_part = bot_part - rc

    # 四角紧固结构（pin / m2_insert / m3_screw / snap_fit），尊重 shield/no_snap 禁区
    no_snap_boxes = [
        (c.bbox_mm[0] - 1.5, c.bbox_mm[1] - 1.5, c.bbox_mm[2] + 1.5, c.bbox_mm[3] + 1.5)
        for c in dut_ir.components
        if c.bbox_mm is not None and (c.semantic_role == "shield" or c.keepout_action == "no_snap")
    ]

    def _in_no_snap(x: float, y: float) -> bool:
        return any(ax0 <= x <= ax1 and ay0 <= y <= ay1 for ax0, ay0, ax1, ay1 in no_snap_boxes)

    fk = params.fastener_type
    fastener_spec: FastenerSpec
    if fk == "m2_insert":
        bot_depth = min(4.8, max(2.2, (z_split - z_bot) - 1.2))
        ins_r = 1.6 + hole_comp_r
        clr_r = 1.15 + hole_comp_r
        for hx, hy in corner_holes:
            with BuildPart() as p_hole:
                with Locations((hx, hy, z_split - bot_depth)):
                    Cylinder(radius=ins_r, height=bot_depth + 0.2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with BuildPart() as ch:
                with Locations((hx, hy, z_split - 0.5)):
                    Cylinder(radius=ins_r + 0.25, height=0.6, align=(Align.CENTER, Align.CENTER, Align.MIN))
            bot_part = bot_part - p_hole.part - ch.part
            with BuildPart() as t_hole:
                with Locations((hx, hy, z_split - 0.2)):
                    Cylinder(radius=clr_r, height=(z_top - z_split) + 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with BuildPart() as cb:
                with Locations((hx, hy, z_top - 1.6)):
                    Cylinder(radius=2.1 + hole_comp_r, height=2.2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            top_part = top_part - t_hole.part - cb.part
        fastener_spec = FastenerSpec(
            kind="m2_insert",
            locations_mm=corner_holes,
            hole_diameter_mm=round(ins_r * 2.0, 2),
            boss_outer_diameter_mm=5.6,
            depth_mm=round(bot_depth, 2),
        )
    elif fk == "m3_screw":
        bot_depth = min(5.5, max(2.5, (z_split - z_bot) - 1.2))
        ins_r = 2.0 + hole_comp_r
        clr_r = 1.65 + hole_comp_r
        for hx, hy in corner_holes:
            with BuildPart() as p_hole:
                with Locations((hx, hy, z_split - bot_depth)):
                    Cylinder(radius=ins_r, height=bot_depth + 0.2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            bot_part = bot_part - p_hole.part
            with BuildPart() as t_hole:
                with Locations((hx, hy, z_split - 0.2)):
                    Cylinder(radius=clr_r, height=(z_top - z_split) + 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
            with BuildPart() as cb:
                with Locations((hx, hy, z_top - 2.0)):
                    Cylinder(radius=2.9 + hole_comp_r, height=2.6, align=(Align.CENTER, Align.CENTER, Align.MIN))
            top_part = top_part - t_hole.part - cb.part
        fastener_spec = FastenerSpec(
            kind="m3_screw",
            locations_mm=corner_holes,
            hole_diameter_mm=round(ins_r * 2.0, 2),
            boss_outer_diameter_mm=6.6,
            depth_mm=round(bot_depth, 2),
        )
    elif fk == "snap_fit":
        active_snap_locs = [(hx, hy) for hx, hy in corner_holes if not _in_no_snap(hx, hy)]
        for hx, hy in active_snap_locs:
            tab = _extrude_rect(hx, hy, 3.6, 1.2, z_split - 0.2, z_split + 3.0)
            lip = _extrude_rect(hx, hy + 0.25, 3.6, 1.65, z_split + 2.1, z_split + 2.9)
            bot_part = (bot_part + tab + lip) - keepout
            pocket = _extrude_rect(hx, hy + 0.1, 3.6 + 2.0 * snap_tol, 1.7 + 2.0 * snap_tol, z_split - 0.2, z_split + 3.4)
            top_part = (top_part - pocket) - keepout
        fastener_spec = FastenerSpec(
            kind="snap_fit", locations_mm=active_snap_locs, hole_diameter_mm=round(1.7 + 2.0 * snap_tol, 2), boss_outer_diameter_mm=3.6, depth_mm=3.2
        )
    else:
        pin_r = 1.55 + hole_comp_r
        for hx, hy in corner_holes:
            with BuildPart() as hole:
                with Locations((hx, hy, z_bot - 1.0)):
                    Cylinder(
                        radius=pin_r,
                        height=(z_top - z_bot) + 3.0,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                    )
            bot_part = bot_part - hole.part
            top_part = top_part - hole.part
            with BuildPart() as cb:
                with Locations((hx, hy, z_top - 1.4)):
                    Cylinder(radius=2.8 + hole_comp_r, height=2.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
            top_part = top_part - cb.part
        fastener_spec = FastenerSpec(
            kind="pin", locations_mm=corner_holes, hole_diameter_mm=round(pin_r * 2.0, 2), boss_outer_diameter_mm=5.6, depth_mm=round(z_top - z_bot, 2)
        )

    # v0.8.0 产线级结构特征插件（全部默认关闭，按需独立开关）
    feature_meta: dict[str, Any] = {}
    battery_door_stl_path: str | None = None
    recipe_ref = params.custom_recipe
    use_oring = bool(params.oring_seal_groove or (recipe_ref and recipe_ref.oring_seal_groove))
    use_batt = bool(params.battery_door or (recipe_ref and recipe_ref.battery_door))
    use_led_tubes = bool(params.led_light_tubes or (recipe_ref and recipe_ref.led_light_tubes))
    use_vent_pro = bool(params.vent_grille_pro or (recipe_ref and recipe_ref.vent_grille_pro))
    engrave_txt = params.top_engrave_text or (recipe_ref.top_engrave_text if recipe_ref else "")
    svg_polys = params.logo_svg_polylines or (recipe_ref.logo_svg_polylines if recipe_ref else None)
    if use_oring or use_batt or use_led_tubes or use_vent_pro or svg_polys:
        from jigcraft.cad.interference import board_shapely_polygon
        from jigcraft.cad.shell_features import (
            apply_battery_door,
            apply_engrave_feature,
            apply_led_light_tubes,
            apply_oring_seal_groove,
            apply_vent_grille,
        )

        if use_oring:
            oring_cs = float(params.oring_cs_mm if params.oring_seal_groove else recipe_ref.oring_cs_mm)
            oring_comp = float(
                params.oring_compression_pct if params.oring_seal_groove else recipe_ref.oring_compression_pct
            )
            flange_poly = board_shapely_polygon(dut_ir).buffer(max(3.0, wall + params.pcb_fit_mm + 1.2))
            if hasattr(flange_poly, "geoms"):
                flange_poly = max(flange_poly.geoms, key=lambda g: g.area)
            bot_part, top_part, oring_meta = apply_oring_seal_groove(
                bot_part, top_part, flange_poly, z_split, cs_mm=oring_cs, compression_pct=oring_comp
            )
            feature_meta["oring"] = oring_meta

        if use_batt:
            bw_door = float(params.battery_door_width_mm if params.battery_door else recipe_ref.battery_door_width_mm)
            bh_door = float(params.battery_door_height_mm if params.battery_door else recipe_ref.battery_door_height_mm)
            bot_part, door_part, batt_meta = apply_battery_door(
                bot_part, dut_ir, z_bot, wall, door_width_mm=bw_door, door_height_mm=bh_door
            )
            feature_meta["battery_door"] = batt_meta
            if door_part is not None:
                door_stl = out_dir / "battery_door.stl"
                export_stl(door_part, str(door_stl), tolerance=0.02, angular_tolerance=0.12)
                battery_door_stl_path = str(door_stl)

        if use_led_tubes:
            top_part, tube_meta = apply_led_light_tubes(
                top_part,
                dut_ir,
                z_ceil,
                z_top,
                dia_mm=params.light_tube_dia_mm,
                lens_mm=params.light_tube_lens_mm,
            )
            feature_meta["led_light_tubes"] = tube_meta

        if use_vent_pro:
            avoid = [(hx - 3.6, hy - 3.6, hx + 3.6, hy + 3.6) for hx, hy in corner_holes]
            for l in feat.leds:
                avoid.append((l.x_mm - 2.8, l.y_mm - 2.8, l.x_mm + 2.8, l.y_mm + 2.8))
            vpat = params.vent_pattern if params.vent_grille_pro else recipe_ref.vent_pattern
            top_part, vent_meta = apply_vent_grille(
                top_part, dut_ir, z_ceil, z_top, avoid_zones=avoid, pattern=vpat
            )
            feature_meta["vent_grille_pro"] = vent_meta

        if svg_polys or (engrave_txt and params.top_engrave_text):
            eng_depth = float(params.engrave_depth_mm if params.top_engrave_text else (recipe_ref.engrave_depth_mm if recipe_ref else 0.4))
            top_part, eng_meta = apply_engrave_feature(
                top_part,
                engrave_txt if params.top_engrave_text else "",
                svg_polys,
                z_ceil,
                z_top,
                safe_center=(feat.cx, feat.cy),
                depth_mm=eng_depth,
            )
            feature_meta["engrave"] = eng_meta

    bot_step = out_dir / "bottom_shell.step"
    top_step = out_dir / "top_shell.step"
    asm_step = out_dir / "assembly.step"
    bot_stl = out_dir / "bottom_shell.stl"
    top_stl = out_dir / "top_shell.stl"
    asm_stl = out_dir / "assembly.stl"
    bot_3mf = out_dir / "bottom_shell.3mf"
    top_3mf = out_dir / "top_shell.3mf"

    export_step(bot_part, str(bot_step))
    export_step(top_part, str(top_step))
    export_step(Compound(children=[bot_part, top_part]), str(asm_step))

    export_stl(bot_part, str(bot_stl), tolerance=0.015, angular_tolerance=0.1)
    export_stl(top_part, str(top_stl), tolerance=0.015, angular_tolerance=0.1)

    bm = trimesh.load(str(bot_stl), force="mesh")
    tm = trimesh.load(str(top_stl), force="mesh")
    bm.export(str(bot_3mf), file_type="3mf")
    tm.export(str(top_3mf), file_type="3mf")

    plate_parts: list[tuple[str, trimesh.Trimesh, str]] = [
        ("bottom_shell", bm, "bottom_shell"),
        ("top_shell", tm, "top_shell"),
    ]
    if battery_door_stl_path and Path(battery_door_stl_path).exists():
        plate_parts.append(
            ("battery_door", trimesh.load(battery_door_stl_path, force="mesh"), "battery_door")
        )
    plate_info = export_print_plate_3mf(plate_parts, out_dir / "print_plate.3mf")

    tm_lifted = tm.copy()
    tm_lifted.apply_translation([0.0, 0.0, 8.0])
    trimesh.util.concatenate([bm, tm_lifted]).export(str(asm_stl))

    return FormShellResult(
        ok=bool(bm.is_watertight and tm.is_watertight),
        mode="parametric",
        style_or_mesh="codegen_graft" if is_graft else style,
        scale_factor=1.0,
        outer_extents_mm=(round(odx, 2), round(ody, 2), round(odz, 2)),
        parting_z_mm=round(z_split, 3),
        bottom_shell_stl=str(bot_stl),
        top_shell_stl=str(top_stl),
        assembly_stl=str(asm_stl),
        bottom_shell_3mf=str(bot_3mf),
        top_shell_3mf=str(top_3mf),
        outer_master_stl=str(outer_master_stl),
        bottom_shell_step=str(bot_step),
        top_shell_step=str(top_step),
        assembly_step=str(asm_step),
        ports=feat.ports,
        leds=feat.leds if params.led_windows else [],
        semantic_features=feat.semantic_features if params.semantic_cutouts else [],
        fasteners=fastener_spec,
        alignment_pins_mm=corner_holes,
        warnings=list(feat.port_issues),
        battery_door_stl=battery_door_stl_path,
        feature_meta=feature_meta,
        print_plate_3mf=plate_info["path"],
        print_profile_meta=p_settings,
        overmold_ports=overmold_ports,
    )


def verify_form_interference(
    dut_ir: DutIR,
    bottom_stl: str | Path,
    top_stl: str | Path,
) -> tuple[list[MeshQuality], float, list[ClashRecord], list[str]]:
    """对下壳、上壳执行水密性及与 DUT PCB / 全器件的真实 3D 布尔干涉检测。"""
    bot_mesh = trimesh.load(str(bottom_stl), force="mesh")
    top_mesh = trimesh.load(str(top_stl), force="mesh")
    pcb_mesh = _build_dut_pcb_mesh(dut_ir)
    pcb_t = float(dut_ir.outline.thickness_mm)

    parts = [
        MeshQuality(
            name="bottom_shell",
            is_watertight=bool(bot_mesh.is_watertight),
            volume_mm3=round(abs(float(bot_mesh.volume)), 3),
            triangle_count=int(len(bot_mesh.faces)),
        ),
        MeshQuality(
            name="top_shell",
            is_watertight=bool(top_mesh.is_watertight),
            volume_mm3=round(abs(float(top_mesh.volume)), 3),
            triangle_count=int(len(top_mesh.faces)),
        ),
    ]
    warnings: list[str] = []
    for pq in parts:
        if not pq.is_watertight:
            warnings.append(f"{pq.name} 网格非水密，请检查壁厚或几何布尔边界")

    clashes: list[ClashRecord] = []
    total_vol = 0.0

    for part_name, mesh in (("bottom_shell", bot_mesh), ("top_shell", top_mesh)):
        pv = _bool_intersection_volume(mesh, pcb_mesh)
        if pv > 0.01:
            total_vol += pv
            clashes.append(
                ClashRecord(
                    part=part_name,
                    target_designator="DUT_PCB",
                    volume_mm3=round(pv, 4),
                    target_top_z_mm=round(pcb_t, 3),
                    cavity_ceiling_z_mm=0.0,
                    min_raise_mm=0.5,
                    suggestion="增大 pcb_fit_mm 或检查内腔掏空深度",
                )
            )

        for comp in dut_ir.components:
            if comp.bbox_mm is None:
                continue
            cm = _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm)
            cv = _bool_intersection_volume(mesh, cm)
            if cv > 0.01:
                total_vol += cv
                top_z = (pcb_t + comp.height_mm) if comp.side == "top" else comp.height_mm
                clashes.append(
                    ClashRecord(
                        part=part_name,
                        target_designator=comp.designator or comp.footprint,
                        volume_mm3=round(cv, 4),
                        target_top_z_mm=round(top_z, 3),
                        cavity_ceiling_z_mm=round(top_z, 3),
                        min_raise_mm=0.5,
                        suggestion="增大 clearance_mm 或在自定义网格模式下增大 scale",
                    )
                )

    return parts, round(total_vol, 4), clashes, warnings


def _render_meshes_into_box(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    mesh_specs: list[tuple[trimesh.Trimesh, tuple[int, int, int], tuple[float, float, float]]],
    yaw_deg: float,
    pitch_deg: float,
    max_tris_per_mesh: int = 35000,
) -> None:
    """Painter 算法多三角网格着色渲染（支持背面剔除与 Lambert 光照）。"""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    draw.rounded_rectangle([x0, y0 + 28, x1, y1], radius=10, fill=(13, 21, 38), outline=(40, 53, 72), width=1)

    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)

    def rot(pts: np.ndarray) -> np.ndarray:
        # 绕 Z 轴 yaw，再绕 X 轴 pitch
        x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
        x1_ = x * cy - y * sy
        y1_ = x * sy + y * cy
        z1_ = z
        y2_ = y1_ * cp - z1_ * sp
        z2_ = y1_ * sp + z1_ * cp
        return np.stack([x1_, y2_, z2_], axis=1)

    # 先求整体居中与自适应缩放
    all_pts = []
    prepared: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    for mesh, rgb, offset in mesh_specs:
        m = mesh.copy()
        m.apply_translation(offset)
        faces = m.faces
        if len(faces) > max_tris_per_mesh:
            try:
                m = m.simplify_quadric_decimation(face_count=max_tris_per_mesh)
                faces = m.faces
            except Exception:
                pass
        tris = m.vertices[faces].astype(np.float64)
        all_pts.append(tris.reshape(-1, 3))
        v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
        normals = np.cross(v1 - v0, v2 - v0)
        norms = np.linalg.norm(normals, axis=1, keepdims=True)
        norms[norms < 1e-8] = 1.0
        normals = normals / norms
        prepared.append((tris, normals, np.array(rgb, dtype=np.float64)))

    if not all_pts:
        return
    stacked = np.vstack(all_pts)
    center = (stacked.min(axis=0) + stacked.max(axis=0)) * 0.5
    r_all = rot(stacked - center)
    ux = max(1.0, float(r_all[:, 0].max() - r_all[:, 0].min()))
    uz = max(1.0, float(r_all[:, 2].max() - r_all[:, 2].min()))
    scale = min((bw * 0.80) / ux, ((bh - 40) * 0.80) / uz)

    cx_px = (x0 + x1) * 0.5
    cy_px = (y0 + 28 + y1) * 0.5
    light = np.array([-0.38, -0.58, 0.72], dtype=np.float64)
    light /= np.linalg.norm(light)

    # 使用纯 NumPy 逐像素 Z-buffer 渲染，消除画家算法导致的三角面穿插伪影
    cbuf = np.array(img.crop((x0, y0, x1, y1)), dtype=np.uint8)
    zbuf = np.full((bh, bw), np.inf, dtype=np.float32)

    for tris, normals, base_rgb in prepared:
        flat = rot(tris.reshape(-1, 3) - center).reshape(-1, 3, 3)
        rn = rot(normals)
        # 视线朝向 +Y（屏幕向内），背面剔除：rn[:, 1] >= 0.02 表示背对观察者
        vis_mask = rn[:, 1] < 0.02
        if not np.any(vis_mask):
            continue
        flat = flat[vis_mask]
        rn = rn[vis_mask]
        ndotl = np.clip(np.abs(rn @ light), 0.15, 1.0)
        amb = 0.34 + 0.66 * ndotl

        ux = (cx_px - x0) + flat[:, :, 0] * scale
        vy = (cy_px - y0) - flat[:, :, 2] * scale
        depths = flat[:, :, 1].astype(np.float32)

        cols = np.clip(
            base_rgb[None, :] * amb[:, None],
            0,
            255,
        ).astype(np.uint8)

        for i in range(len(flat)):
            x_a, x_b, x_c = float(ux[i, 0]), float(ux[i, 1]), float(ux[i, 2])
            y_a, y_b, y_c = float(vy[i, 0]), float(vy[i, 1]), float(vy[i, 2])
            area = (x_b - x_a) * (y_c - y_a) - (x_c - x_a) * (y_b - y_a)
            if abs(area) < 1e-6:
                continue
            ix0 = max(0, int(math.floor(min(x_a, x_b, x_c))))
            ix1 = min(bw, int(math.ceil(max(x_a, x_b, x_c))) + 1)
            iy0 = max(0, int(math.floor(min(y_a, y_b, y_c))))
            iy1 = min(bh, int(math.ceil(max(y_a, y_b, y_c))) + 1)
            if ix0 >= ix1 or iy0 >= iy1:
                continue

            xs = np.arange(ix0, ix1, dtype=np.float32) + 0.5
            ys = np.arange(iy0, iy1, dtype=np.float32) + 0.5
            gx, gy = np.meshgrid(xs, ys)
            inv_area = 1.0 / area
            w0 = ((x_b - gx) * (y_c - gy) - (x_c - gx) * (y_b - gy)) * inv_area
            w1 = ((x_c - gx) * (y_a - gy) - (x_a - gx) * (y_c - gy)) * inv_area
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue

            z_pix = w0 * depths[i, 0] + w1 * depths[i, 1] + w2 * depths[i, 2]
            z_sub = zbuf[iy0:iy1, ix0:ix1]
            hit = inside & (z_pix < z_sub)
            if np.any(hit):
                z_sub[hit] = z_pix[hit]
                cbuf[iy0:iy1, ix0:ix1][hit] = cols[i]

    img.paste(Image.fromarray(cbuf), (x0, y0))


def render_form_preview_png(
    dut_ir: DutIR,
    result: FormShellResult,
    out_png: str | Path,
) -> str:
    """渲染 2x2 着色 3D 工程预览图（合盖视图 / 爆炸装配视图 / 模具或俯视图 / 门禁摘要）。"""
    w, h = 1400, 960
    img = Image.new("RGB", (w, h), (11, 17, 32))
    draw = ImageDraw.Draw(img)
    f_title, f_body, f_mono, f_sm = _load_fonts()

    draw.line([(w // 2, 0), (w // 2, h)], fill=(40, 53, 72), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(40, 53, 72), width=2)

    bot_mesh = trimesh.load(result.bottom_shell_stl, force="mesh")
    top_mesh = trimesh.load(result.top_shell_stl, force="mesh")
    pcb_mesh = _build_dut_pcb_mesh(dut_ir)
    pcb_t = float(dut_ir.outline.thickness_mm)
    comp_meshes = [
        _build_component_mesh(c.bbox_mm, c.side, pcb_t, c.height_mm)
        for c in dut_ir.components
        if c.bbox_mm is not None
    ]
    comp_combined = trimesh.util.concatenate(comp_meshes) if comp_meshes else None

    # Panel 1: 装配态 3/4 等轴测视图
    p1 = (16, 12, w // 2 - 16, h // 2 - 12)
    draw.text((p1[0] + 6, p1[1]), f"1. Assembled Shell ({result.mode}: {result.style_or_mesh})", fill=(56, 189, 248), font=f_title)
    _render_meshes_into_box(
        img,
        draw,
        p1,
        [(bot_mesh, (56, 189, 248), (0.0, 0.0, 0.0)), (top_mesh, (203, 213, 225), (0.0, 0.0, 0.0))],
        yaw_deg=35.0,
        pitch_deg=32.0,
    )

    # Panel 2: 爆炸视图（下壳 + DUT PCB & 器件 + 上壳）
    p2 = (w // 2 + 16, 12, w - 16, h // 2 - 12)
    draw.text((p2[0] + 6, p2[1]), "2. Exploded Fit View (Bottom + DUT PCB + Top)", fill=(52, 211, 153), font=f_title)
    explode_specs: list[tuple[trimesh.Trimesh, tuple[int, int, int], tuple[float, float, float]]] = [
        (bot_mesh, (56, 189, 248), (0.0, 0.0, -14.0)),
        (pcb_mesh, (16, 185, 129), (0.0, 0.0, 0.0)),
        (top_mesh, (245, 158, 11), (0.0, 0.0, 16.0)),
    ]
    if comp_combined is not None:
        explode_specs.append((comp_combined, (251, 146, 60), (0.0, 0.0, 0.0)))
    _render_meshes_into_box(img, draw, p2, explode_specs, yaw_deg=38.0, pitch_deg=26.0)

    # Panel 3: 翻模模具开模视图 或 顶面特征俯视图
    p3 = (16, h // 2 + 12, w // 2 - 16, h - 12)
    if result.mold is not None:
        draw.text((p3[0] + 6, p3[1]), f"3. Two-Part Mold Split ({result.mold.target}, Sprue + Vents + Keys)", fill=(192, 132, 252), font=f_title)
        mb_mesh = trimesh.load(result.mold.mold_bottom_stl, force="mesh")
        mt_mesh = trimesh.load(result.mold.mold_top_stl, force="mesh")
        _render_meshes_into_box(
            img,
            draw,
            p3,
            [(mb_mesh, (99, 102, 241), (0.0, 0.0, -6.0)), (mt_mesh, (232, 121, 249), (0.0, 0.0, 12.0))],
            yaw_deg=35.0,
            pitch_deg=30.0,
        )
    else:
        draw.text((p3[0] + 6, p3[1]), "3. Top Orthographic Detail (Visor / LEDs / Cutouts)", fill=(192, 132, 252), font=f_title)
        _render_meshes_into_box(
            img,
            draw,
            p3,
            [(bot_mesh, (56, 189, 248), (0.0, 0.0, 0.0)), (top_mesh, (226, 232, 240), (0.0, 0.0, 0.0))],
            yaw_deg=0.0,
            pitch_deg=86.0,
        )

    # Panel 4: 工程验收门禁与参数摘要
    p4 = (w // 2 + 16, h // 2 + 12, w - 16, h - 12)
    draw.text((p4[0] + 6, p4[1]), "4. Form & Mold Gate Verification", fill=(248, 250, 252), font=f_title)
    draw.rounded_rectangle([p4[0], p4[1] + 28, p4[2], p4[3]], radius=10, fill=(17, 24, 39), outline=(40, 53, 72), width=1)

    lx = p4[0] + 24
    ly = p4[1] + 48
    step_y = 28
    status_col = (16, 185, 129) if result.ok else (239, 68, 68)
    lines: list[tuple[str, tuple[int, int, int]]] = [
        (f"GATE STATUS    : {'PASS' if result.ok else 'FAIL'}", status_col),
        (f"PROJECT        : {dut_ir.project_name} ({dut_ir.outline.width_mm:.1f} x {dut_ir.outline.height_mm:.1f} mm)", (241, 245, 249)),
        (f"MODE / STYLE   : {result.mode} / {result.style_or_mesh} (scale={result.scale_factor:.3f}x)", (241, 245, 249)),
        (f"OUTER EXTENTS  : {result.outer_extents_mm[0]:.1f} x {result.outer_extents_mm[1]:.1f} x {result.outer_extents_mm[2]:.1f} mm", (241, 245, 249)),
        (f"PARTING Z      : {result.parting_z_mm:.2f} mm | PINS/HOLES: {len(result.alignment_pins_mm)}", (148, 163, 184)),
        (f"INTERFERENCE   : {result.total_interference_volume_mm3:.4f} mm3 (target = 0.0000)", (16, 185, 129) if result.total_interference_volume_mm3 == 0.0 else (239, 68, 68)),
        (f"PORT OPENINGS  : {', '.join(f'{p.designator}({p.edge})' for p in result.ports) or 'None'}", (56, 189, 248)),
        (f"LED WINDOWS    : {', '.join(l.designator for l in result.leds) or 'None'}", (245, 158, 11)),
    ]
    for pq in result.parts:
        lines.append(
            (f"MESH [{pq.name:12s}] : watertight={pq.is_watertight}, vol={pq.volume_mm3:.1f} mm3, tris={pq.triangle_count}", (203, 213, 225))
        )
    if result.mold is not None:
        lines.append(
            (f"MOLD [{result.mold.target:6s}]      : bot_wt={result.mold.mold_bottom_watertight}, top_wt={result.mold.mold_top_watertight}, keys={len(result.mold.registration_keys_mm)}, vents={len(result.mold.vent_xys_mm)}", (192, 132, 252))
        )

    if result.verification:
        vchecks = result.verification.get("checks", [])
        n_pass = sum(1 for c in vchecks if c.get("passed"))
        n_warn = sum(1 for c in vchecks if not c.get("passed") and c.get("severity") == "warning")
        n_err = sum(1 for c in vchecks if not c.get("passed") and c.get("severity") != "warning")
        vcol = (16, 185, 129) if n_err == 0 else (239, 68, 68)
        lines.append((f"INDEP VERIFY   : {n_pass}/{len(vchecks)} PASS ({n_warn} warn, {n_err} err)", vcol))

    for idx, (txt, col) in enumerate(lines):
        draw.text((lx, ly + idx * step_y), txt, fill=col, font=f_mono if idx < 8 else f_sm)

    out_path = Path(out_png)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path))
    return str(out_path)


def generate_form_enclosure(
    dut_ir: DutIR,
    output_dir: str | Path,
    params: FormShellParams | None = None,
    custom_outer_solid: bd.Part | None = None,
    progress_cb: Any = None,
    cancel_event: Any = None,
) -> FormShellResult:
    """统一入口：生成参数化异形外壳或自定义 3D 网格外壳 + 可选两片式翻模模具 + 干涉核验 + 爆炸图/BOM。"""
    p = params or FormShellParams()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    def _tick(stage: str, pct: int, msg: str) -> None:
        if cancel_event is not None and cancel_event.is_set():
            from jigcraft.job_manager import JobCancelledError

            raise JobCancelledError("任务已中止")
        if progress_cb is not None:
            progress_cb(stage, pct, msg)

    _tick("build_shell", 25, "正在构建外壳几何主体与特征…")
    if p.mesh_path and custom_outer_solid is None:
        res = build_mesh_enclosure(dut_ir, p.mesh_path, out_dir, p)
        res.boolean_engine = "manifold3d"
    else:
        res = build_parametric_form_shell(dut_ir, out_dir, p, custom_outer_solid=custom_outer_solid)
        res.boolean_engine = "build123d"

    _tick("interference_check", 65, "正在执行 3D 干涉与拔模核验…")

    if p.export_hybrid_step and res.mode == "custom_mesh":
        from jigcraft.cad.hybrid_step import export_hybrid_assembly_step

        hybrid_info = export_hybrid_assembly_step(
            dut_ir,
            res.bottom_shell_stl,
            res.top_shell_stl,
            out_dir / "assembly_hybrid.step",
        )
        res.assembly_step = hybrid_info["step_path"]
        res.hybrid_step_info = hybrid_info

    if p.draft_analysis:
        outer_master_mesh = trimesh.load(res.outer_master_stl, force="mesh")
        draft_rep = analyze_mesh_draft(
            outer_master_mesh,
            parting_z_mm=None if p.auto_parting_z else res.parting_z_mm,
            min_draft_deg=p.min_draft_deg,
        )
        draft_png = render_draft_heatmap_png(
            outer_master_mesh, draft_rep, out_dir / "draft_heatmap.png"
        )
        draft_rep.heatmap_png = draft_png
        (out_dir / "draft_report.json").write_text(
            draft_rep.model_dump_json(indent=2), encoding="utf-8"
        )
        res.draft_report = draft_rep.model_dump()
        res.draft_heatmap_png = draft_png

    # 可选生成两片式硅胶/树脂翻模模具
    if p.generate_mold:
        target_map = {
            "outer": res.outer_master_stl,
            "top": res.top_shell_stl,
            "bottom": res.bottom_shell_stl,
        }
        master_mesh = trimesh.load(target_map[p.mold_target], force="mesh")
        if p.mold_target == "outer":
            mold_part_z = (
                float(res.draft_report["recommended_parting_z_mm"])
                if p.auto_parting_z and res.draft_report is not None
                else res.parting_z_mm
            )
        else:
            mold_part_z = None
        mold_res = build_two_part_mold(
            master_mesh,
            out_dir / "mold",
            target=p.mold_target,
            mold_wall_mm=p.mold_wall_mm,
            parting_z_mm=mold_part_z,
            mold_mode=p.mold_mode,
        )
        res.mold = mold_res

    if p.optimize_print_orientation:
        dfam_targets = [
            ("bottom_shell", res.bottom_shell_stl, out_dir / "bottom_shell_printable.stl"),
            ("top_shell", res.top_shell_stl, out_dir / "top_shell_printable.stl"),
        ]
        if res.mold is not None:
            mold_dir = Path(res.mold.mold_bottom_stl).parent
            dfam_targets.extend(
                [
                    ("mold_bottom", res.mold.mold_bottom_stl, mold_dir / "mold_bottom_printable.stl"),
                    ("mold_top", res.mold.mold_top_stl, mold_dir / "mold_top_printable.stl"),
                ]
            )
        dfam_list = []
        for pname, src_p, dst_p in dfam_targets:
            m_src = trimesh.load(src_p, force="mesh")
            dfam_list.append(optimize_print_orientation(m_src, pname, src_p, dst_p).model_dump())
        res.dfam_orientations = dfam_list

    parts, total_vol, clashes, warnings = verify_form_interference(
        dut_ir, res.bottom_shell_stl, res.top_shell_stl
    )
    res.parts = parts
    res.total_interference_volume_mm3 = total_vol
    res.clashes = clashes
    res.warnings.extend(warnings)

    mold_ok = True
    if res.mold is not None:
        mold_ok = res.mold.mold_bottom_watertight and res.mold.mold_top_watertight
        if not mold_ok:
            res.warnings.append("模具上下模存在非水密网格")

    report = verify_form_result(dut_ir, res, p)
    res.verification = report.model_dump()
    for chk in report.checks:
        if not chk.passed and chk.detail and chk.detail not in res.warnings:
            res.warnings.append(chk.detail)

    res.ok = (
        total_vol == 0.0
        and all(pq.is_watertight for pq in parts)
        and mold_ok
        and report.passed
    )

    _tick("render", 85, "正在渲染预览图、装配爆炸图与机械 BOM…")
    preview_path = render_form_preview_png(dut_ir, res, out_dir / "form_preview.png")
    res.preview_png = preview_path

    # v0.8.0: 始终输出装配爆炸图与机械结构 BOM（Markdown + SA-04 公式中和 CSV）
    try:
        from jigcraft.cad.interference import _build_dut_pcb_mesh
        from jigcraft.cad.shell_features import generate_mechanical_bom, render_exploded_view_png

        bm_e = trimesh.load(res.bottom_shell_stl, force="mesh")
        tm_e = trimesh.load(res.top_shell_stl, force="mesh")
        pcb_e = _build_dut_pcb_mesh(dut_ir)
        exp_parts: list[tuple[str, trimesh.Trimesh, tuple[int, int, int], float]] = [
            ("底壳 (Bottom)", bm_e, (71, 85, 105), -25.0),
            ("PCB (DUT)", pcb_e, (16, 185, 129), 0.0),
            ("顶盖 (Top)", tm_e, (59, 130, 246), 25.0),
        ]
        bom_parts: list[tuple[str, trimesh.Trimesh]] = [
            ("bottom_shell", bm_e),
            ("top_shell", tm_e),
        ]
        if res.battery_door_stl and Path(res.battery_door_stl).exists():
            door_e = trimesh.load(res.battery_door_stl, force="mesh")
            exp_parts.append(("电池仓盖", door_e, (245, 158, 11), -45.0))
            bom_parts.append(("battery_door", door_e))
        res.exploded_view_png = render_exploded_view_png(exp_parts, out_dir / "exploded_view.png")
        md_p, csv_p, bom_rows = generate_mechanical_bom(
            dut_ir, p.fastener_type, res.feature_meta, bom_parts, out_dir
        )
        res.mechanical_bom_md = md_p
        res.mechanical_bom_csv = csv_p
        res.mechanical_bom = bom_rows
    except Exception as exc:
        res.warnings.append(f"exploded_view/bom skipped: {exc}")

    (out_dir / "form_result.json").write_text(res.model_dump_json(indent=2), encoding="utf-8")
    return res
