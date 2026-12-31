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


def _load_fonts() -> tuple[Any, Any, Any, Any, Any]:
    """Load reliable CJK + monospace fonts with graceful fallback."""
    def _pick(paths: list[str], size: int) -> Any:
        for p in paths:
            if Path(p).exists():
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    bold_cjk = [
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    reg_cjk = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    mono = [
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        *reg_cjk,
    ]
    return (
        _pick(bold_cjk, 18),  # f_header
        _pick(bold_cjk, 15),  # f_title
        _pick(reg_cjk, 14),   # f_body
        _pick(mono, 13),      # f_mono
        _pick(reg_cjk, 12),   # f_sm
    )


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    """Truncate text with ellipsis if rendered width exceeds max_width."""
    if max_width <= 12:
        return ""
    if draw.textlength(text, font=font) <= max_width:
        return text
    out = text
    while len(out) > 1 and draw.textlength(out + "…", font=font) > max_width:
        out = out[:-1]
    return out + "…"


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

    style = params.style
    is_graft = custom_outer_solid is not None
    recipe = params.custom_recipe or CustomShellRecipe()

    use_faceplate = bool(
        not is_graft
        and style != "open_frame"
        and (
            params.acrylic_faceplate
            or (style == "custom" and recipe.acrylic_faceplate)
            or style == "sandwich"
        )
    )
    fp_t = max(1.0, min(3.5, float(params.faceplate_thickness_mm)))
    fp_tol = max(0.1, min(0.6, float(params.faceplate_tolerance_mm)))

    margin = max(7.2, wall + 4.8)
    body_w = feat.width_mm + 2.0 * margin
    body_h = feat.height_mm + 2.0 * margin

    bot_wall_eff = max(2.0, wall)
    if style == "custom" and not is_graft:
        if recipe.mount_feature == "magnet_recess":
            bot_wall_eff = max(bot_wall_eff, 3.8)
        elif recipe.mount_feature == "carbon_tube":
            bot_wall_eff = max(bot_wall_eff, 3.0)

    z_bot = -(bot_clear + bot_wall_eff)
    z_split = pcb_t
    z_ceil = pcb_t + top_clear
    top_wall_eff = max(3.4, wall + fp_t * 0.65) if use_faceplate else max(2.6, wall + 0.6)
    z_top = z_ceil + top_wall_eff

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
                elif mf_kind == "extrusion_2020":
                    lr_ports = sum(1 for p in feat.ports if p.edge in ("left", "right"))
                    tb_ports = sum(1 for p in feat.ports if p.edge in ("top", "bottom"))
                    ear_h_z = min(4.2, max(3.6, z_split - z_bot))
                    ear_w, ear_d = 16.0, 14.0
                    if lr_ports >= tb_ports:
                        # 放到上下对边，避开左右侧插口
                        for sy in (-1.0, 1.0):
                            ey = cy + sy * (body_h * 0.5 + ear_d * 0.5 - 2.2)
                            hy = cy + sy * (body_h * 0.5 + 6.8)
                            ear = _extrude_rect_rounded(cx, ey, ear_w, ear_d, 2.5, z_bot, z_bot + ear_h_z)
                            ridge = _extrude_rect(cx, hy, 5.8, ear_d - 4.0, z_bot - 1.8, z_bot + 0.3)
                            with BuildPart(mode=Mode.PRIVATE) as eh:
                                with Locations((cx, hy, z_bot - 2.5)):
                                    Cylinder(radius=2.25, height=ear_h_z + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
                            outer_bp.part = outer_bp.part + ear + ridge - eh.part
                    else:
                        # 放到左右对边
                        for sx in (-1.0, 1.0):
                            ex = cx + sx * (body_w * 0.5 + ear_d * 0.5 - 2.2)
                            hx = cx + sx * (body_w * 0.5 + 6.8)
                            ear = _extrude_rect_rounded(ex, cy, ear_d, ear_w, 2.5, z_bot, z_bot + ear_h_z)
                            ridge = _extrude_rect(hx, cy, ear_d - 4.0, 5.8, z_bot - 1.8, z_bot + 0.3)
                            with BuildPart(mode=Mode.PRIVATE) as eh:
                                with Locations((hx, cy, z_bot - 2.5)):
                                    Cylinder(radius=2.25, height=ear_h_z + 4.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
                            outer_bp.part = outer_bp.part + ear + ridge - eh.part
                elif mf_kind == "carbon_tube":
                    tube_d = max(10.0, min(30.0, float(recipe.carbon_tube_dia_mm)))
                    tube_r = (tube_d + 0.4) * 0.5  # 预留 0.2mm 硅胶垫防滑层余量
                    saddle_len = min(body_h * 0.62, max(16.0, tube_d + 6.0))
                    saddle_w = tube_d + 16.0
                    tube_cz = z_bot - tube_r - 1.8
                    saddle_z0 = tube_cz
                    saddle_z1 = z_bot + 1.5
                    saddle = _extrude_rect_rounded(cx, cy, saddle_w, saddle_len, 2.4, saddle_z0, saddle_z1)
                    with BuildPart(mode=Mode.PRIVATE) as tube_cut:
                        with BuildSketch(Plane.XZ.offset(-(cy - saddle_len * 0.5 - 2.0))):
                            with Locations((cx, tube_cz)):
                                bd.Circle(radius=tube_r)
                        extrude(amount=saddle_len + 4.0)
                    ear_x_off = tube_r + 4.6
                    bolt_holes = None
                    for sx in (-1.0, 1.0):
                        with BuildPart(mode=Mode.PRIVATE) as bh:
                            with Locations((cx + sx * ear_x_off, cy, saddle_z0 - 1.0)):
                                Cylinder(radius=1.65, height=(saddle_z1 - saddle_z0) + 2.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
                        bolt_holes = bh.part if bolt_holes is None else (bolt_holes + bh.part)
                    outer_bp.part = outer_bp.part + (saddle - tube_cut.part - bolt_holes)

            elif style == "open_frame":
                max_port_top = max((p.z_top_mm for p in feat.ports), default=z_split + 2.0)
                z_top = max(z_split + max(4.0, wall + 1.8), max_port_top + max(2.2, wall))
                z_top_eff = z_top
                outer_bp.part = _extrude_rect_rounded(cx, cy, body_w, body_h, 3.5, z_bot, z_top)

            elif style == "sandwich":
                z_top = z_ceil + max(3.4, wall + fp_t * 0.65)
                z_top_eff = z_top
                outer_bp.part = _extrude_rect_rounded(cx, cy, body_w, body_h, 4.5, z_bot, z_top)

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
    elif style == "open_frame":
        # 开放式护框：整片顶面沿板框外沿全通开窗，形成完整单连通围框，板边排针/排母也绝不遮挡或被切碎
        open_w = max(8.0, feat.width_mm + 2.0 * eff_pcb_fit)
        open_h = max(8.0, feat.height_mm + 2.0 * eff_pcb_fit)
        top_part = top_part - _extrude_rect_rounded(
            cx, cy, open_w, open_h, 1.5, z_split - 0.3, max(z_top, z_top_eff) + 8.0
        )
    elif style == "sandwich":
        # 极客三明治中框：中心大窗全通透，顶面亚克力面板沉台统一在后续 faceplate 步骤切割
        open_w = max(8.0, feat.width_mm - 1.2)
        open_h = max(8.0, feat.height_mm - 1.2)
        top_part = top_part - _extrude_rect_rounded(
            cx, cy, open_w, open_h, 2.2, z_split - 0.3, max(z_top, z_top_eff) + 8.0
        )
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

    # LED 导光通孔（open_frame / sandwich 顶面已全开，无需额外打孔）
    if params.led_windows and feat.leds and style not in ("open_frame", "sandwich"):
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

    # 语义开窗与悬臂按压键帽（display 视窗 / button U 型悬臂槽 + 下伸按压柱；open_frame / sandwich 顶面全开跳过）
    if params.semantic_cutouts and feat.semantic_features and style not in ("open_frame", "sandwich"):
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
            elif sf.kind == "rotary":
                shaft_r = 3.8
                with BuildPart() as rot_cut:
                    with Locations((sf.x_mm, sf.y_mm, z_ceil - 0.4)):
                        Cylinder(
                            radius=shaft_r,
                            height=(top_cut_z_hi - (z_ceil - 0.4)),
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                        )
                top_part = top_part - rot_cut.part
                pad_r = shaft_r + 1.2
                obstacles.append((sf.x_mm - pad_r, sf.y_mm - pad_r, sf.x_mm + pad_r, sf.y_mm + pad_r))
            elif sf.kind == "button":
                buttons.append(sf)

        if buttons:
            top_part = _cut_semantic_buttons(
                top_part, buttons, obstacles, z_ceil, top_cut_z_hi, params.clearance_mm
            )

    # 顶部散热栅格（3 条平行圆角长槽；open_frame / sandwich 顶面全开跳过）
    if params.vent_grille and style not in ("open_frame", "sandwich"):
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

    # v0.8.0 / v1.0 语义级器件避让：top_cutout (立式排针/排母/直插插座顶盖自动开窗，含杜邦/PH 插拔余量)、side_slot (FPC 边沿出线槽)
    d_min_x, d_min_y, d_max_x, d_max_y = feat.bbox_mm
    port_des = {p.designator for p in feat.ports}
    header_cutouts: list[dict[str, Any]] = []
    header_margin = max(0.2, float(params.header_cutout_margin_mm))
    min_bound_x = float(obbox.min.X) + 1.2
    max_bound_x = float(obbox.max.X) - 1.2
    min_bound_y = float(obbox.min.Y) + 1.2
    max_bound_y = float(obbox.max.Y) - 1.2
    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        ccx, ccy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
        cw, ch = max(1.0, bx1 - bx0), max(1.0, by1 - by0)
        if (
            style not in ("open_frame", "sandwich")
            and comp.keepout_action == "top_cutout"
            and comp.side == "top"
            and comp.designator not in port_des
            and (params.header_top_cutouts or comp.semantic_role != "header")
        ):
            cx0 = max(min_bound_x, bx0 - header_margin)
            cy0 = max(min_bound_y, by0 - header_margin)
            cx1 = min(max_bound_x, bx1 + header_margin)
            cy1 = min(max_bound_y, by1 + header_margin)
            cut_w = max(1.5, cx1 - cx0)
            cut_h = max(1.5, cy1 - cy0)
            cut_cx = (cx0 + cx1) * 0.5
            cut_cy = (cy0 + cy1) * 0.5
            cut_r = min(0.8, cut_w * 0.25, cut_h * 0.25)
            try:
                top_part = top_part - _extrude_rect_rounded(
                    cut_cx, cut_cy, cut_w, cut_h, cut_r, z_ceil - 0.5, max(z_top, z_top_eff) + 8.0
                )
                header_cutouts.append(
                    {
                        "designator": comp.designator,
                        "footprint": comp.footprint,
                        "x_mm": round(cut_cx, 2),
                        "y_mm": round(cut_cy, 2),
                        "width_mm": round(cut_w, 2),
                        "height_mm": round(cut_h, 2),
                    }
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
    if style == "custom" and recipe_ref is not None and recipe_ref.mount_feature != "none":
        mf_meta: dict[str, Any] = {"kind": recipe_ref.mount_feature}
        if recipe_ref.mount_feature == "carbon_tube":
            mf_meta["carbon_tube_dia_mm"] = round(float(recipe_ref.carbon_tube_dia_mm), 2)
        elif recipe_ref.mount_feature == "magnet_recess":
            mag_r = 4.15  # 适配 Ø8x2mm 强磁铁
            mag_depth = 2.2
            mx_off = max(6.0, min(body_w * 0.5 - 7.0, feat.width_mm * 0.5 - 3.5))
            my_off = max(6.0, min(body_h * 0.5 - 7.0, feat.height_mm * 0.5 - 3.5))
            mag_locs: list[tuple[float, float]] = []
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    mx, my = cx + sx * mx_off, cy + sy * my_off
                    with BuildPart() as mcut:
                        with Locations((mx, my, z_bot - 0.1)):
                            Cylinder(
                                radius=mag_r,
                                height=mag_depth + 0.1,
                                align=(Align.CENTER, Align.CENTER, Align.MIN),
                            )
                    bot_part = bot_part - mcut.part
                    mag_locs.append((round(mx, 2), round(my, 2)))
            mf_meta["magnet_dia_mm"] = 8.0
            mf_meta["recess_depth_mm"] = mag_depth
            mf_meta["locations_mm"] = mag_locs
        feature_meta["mount_feature"] = mf_meta

    # 线束扎带防拉脱锚点（cable_tie_anchors）
    use_cable_ties = bool(params.cable_tie_anchors or (style == "custom" and recipe_ref and recipe_ref.cable_tie_anchors))
    if use_cable_ties and feat.ports:
        tie_meta: list[dict[str, Any]] = []
        edge_ports: dict[str, list[Any]] = {}
        for p in feat.ports:
            edge_ports.setdefault(p.edge, []).append(p)
        body_min_x = cx - body_w * 0.5
        body_max_x = cx + body_w * 0.5
        body_min_y = cy - body_h * 0.5
        body_max_y = cy + body_h * 0.5
        for p in feat.ports:
            px, py = float(p.center_xy[0]), float(p.center_xy[1])
            nx, ny = float(p.outward_normal[0]), float(p.outward_normal[1])
            tx, ty = -ny, nx
            base_off = max(6.8, float(p.width_mm) * 0.5 + 3.2)
            # 优先选取不与同边其他接口重叠的一侧
            chosen_xy: tuple[float, float] | None = None
            for sign in (1.0, -1.0):
                cand_x = px + tx * sign * base_off
                cand_y = py + ty * sign * base_off
                # 贴壳体主体外墙边缘偏移（不受挂耳/抱箍外扩 bbox 干扰）
                if p.edge == "left":
                    wall_x, wall_y = body_min_x - 1.6, cand_y
                elif p.edge == "right":
                    wall_x, wall_y = body_max_x + 1.6, cand_y
                elif p.edge == "bottom":
                    wall_x, wall_y = cand_x, body_min_y - 1.6
                else:
                    wall_x, wall_y = cand_x, body_max_y + 1.6
                # 限制在板框范围内
                if p.edge in ("left", "right") and not (d_min_y - 1.0 <= wall_y <= d_max_y + 1.0):
                    continue
                if p.edge in ("bottom", "top") and not (d_min_x - 1.0 <= wall_x <= d_max_x + 1.0):
                    continue
                clash_other = False
                for op in edge_ports.get(p.edge, []):
                    if op.designator == p.designator:
                        continue
                    dist_t = abs((cand_x - op.center_xy[0]) * tx + (cand_y - op.center_xy[1]) * ty)
                    if dist_t < (float(op.width_mm) * 0.5 + 2.8):
                        clash_other = True
                        break
                if not clash_other:
                    chosen_xy = (wall_x, wall_y)
                    break
            if chosen_xy is None:
                continue
            ax, ay = chosen_xy
            bridge_z1 = min(z_split, z_bot + 4.4)
            bridge_h = max(2.6, bridge_z1 - z_bot)
            if p.edge in ("left", "right"):
                bw_tie, bh_tie = 5.4, 5.2
                sw_tie, sh_tie = 1.8, 3.4
                sx_off = -0.6 if p.edge == "left" else 0.6
                sy_off = 0.0
            else:
                bw_tie, bh_tie = 5.2, 5.4
                sw_tie, sh_tie = 3.4, 1.8
                sx_off = 0.0
                sy_off = -0.6 if p.edge == "bottom" else 0.6
            bridge = _extrude_rect_rounded(ax, ay, bw_tie, bh_tie, 0.9, z_bot, z_bot + bridge_h)
            slot = _extrude_rect(ax + sx_off, ay + sy_off, sw_tie, sh_tie, z_bot - 0.5, z_bot + bridge_h + 0.5)
            try:
                bot_part = bot_part + (bridge - slot)
                tie_meta.append(
                    {
                        "designator": p.designator,
                        "edge": p.edge,
                        "anchor_xy": [round(ax, 2), round(ay, 2)],
                    }
                )
            except Exception:
                continue
        feature_meta["cable_tie_anchors"] = {
            "enabled": True,
            "count": len(tie_meta),
            "items": tie_meta,
        }

    # 嘉立创亚克力面板沉台槽 + 1:1 DXF/SVG 联产导出
    faceplate_dxf_path: str | None = None
    faceplate_svg_path: str | None = None
    faceplate_meta: dict[str, Any] = {}
    if use_faceplate:
        from jigcraft.cad.faceplate_export import export_acrylic_faceplate

        recess_w = max(12.0, body_w - 2.0 * max(2.2, wall))
        recess_h = max(12.0, body_h - 2.0 * max(2.2, wall))
        recess_r = max(1.2, min(4.0, (recipe.corner_radius_mm if style == "custom" else 4.0) - 1.0))
        slope_deg_eff = (
            max(6.0, min(35.0, float(recipe.slope_deg or 18.0)))
            if (style == "custom" and recipe.body_shape == "sloped_console")
            else 0.0
        )
        if slope_deg_eff > 0.5:
            rad = math.radians(slope_deg_eff)
            y_front = cy - body_h * 0.5 - 4.0
            z_front_top = z_top + 0.8
            z_center_slope = z_front_top + (cy - y_front) * math.tan(rad)
            recess_h_proj = recess_h / max(0.5, math.cos(rad))
            slope_plane = Plane(
                origin=(cx, cy, z_center_slope),
                x_dir=(1.0, 0.0, 0.0),
                z_dir=(0.0, -math.sin(rad), math.cos(rad)),
            )
            with BuildPart() as fp_cut:
                with BuildSketch(slope_plane):
                    RectangleRounded(recess_w, recess_h_proj, recess_r)
                extrude(amount=-fp_t, mode=Mode.ADD)
                with BuildSketch(slope_plane):
                    RectangleRounded(recess_w, recess_h_proj, recess_r)
                extrude(amount=4.0, mode=Mode.ADD)
            top_part = top_part - fp_cut.part
        else:
            top_part = top_part - _extrude_rect_rounded(
                cx, cy, recess_w, recess_h, recess_r, z_top - fp_t, max(z_top, z_top_eff) + 4.0
            )
        faceplate_meta = export_acrylic_faceplate(
            center_xy=(cx, cy),
            recess_w_mm=recess_w,
            recess_h_mm=recess_h,
            corner_radius_mm=recess_r,
            thickness_mm=fp_t,
            tolerance_mm=fp_tol,
            feat=feat,
            corner_holes=corner_holes,
            fastener_type=params.fastener_type,
            header_cutouts=header_cutouts,
            top_cutouts=recipe.top_cutouts if style == "custom" else None,
            engrave_text=params.top_engrave_text or (recipe.top_engrave_text if style == "custom" else ""),
            project_name=dut_ir.project_name,
            slope_deg=slope_deg_eff,
            out_dir=out_dir,
        )
        faceplate_dxf_path = faceplate_meta["dxf_path"]
        faceplate_svg_path = faceplate_meta["svg_path"]
        feature_meta["faceplate"] = faceplate_meta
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
        header_cutouts=header_cutouts,
        faceplate_dxf=faceplate_dxf_path,
        faceplate_svg=faceplate_svg_path,
        faceplate_meta=faceplate_meta,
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
    stage_bg: tuple[int, int, int] = (247, 249, 252),
    card_bg: tuple[int, int, int] = (255, 255, 255),
    border_col: tuple[int, int, int] = (212, 220, 230),
) -> None:
    """Z-buffer 多三角网格着色渲染（Light Studio CAD 卡片容器 + 背面剔除 + Lambert 光照）。"""
    x0, y0, x1, y1 = box
    draw.rounded_rectangle([x0, y0, x1, y1], radius=10, fill=card_bg, outline=border_col, width=1)
    sx0, sy0, sx1, sy1 = x0 + 10, y0 + 38, x1 - 10, y1 - 10
    draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=7, fill=stage_bg, outline=(228, 234, 242), width=1)

    rx0, ry0, rx1, ry1 = sx0 + 1, sy0 + 1, sx1 - 1, sy1 - 1
    sbw, sbh = rx1 - rx0, ry1 - ry0
    if sbw <= 4 or sbh <= 4:
        return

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
    prepared: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    for mesh, rgb, offset in mesh_specs:
        if mesh is None or mesh.is_empty or len(mesh.faces) == 0:
            continue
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
    ux_span = max(1.0, float(r_all[:, 0].max() - r_all[:, 0].min()))
    uz_span = max(1.0, float(r_all[:, 2].max() - r_all[:, 2].min()))
    scale = min((sbw * 0.82) / ux_span, (sbh * 0.82) / uz_span)

    cx_px = (rx0 + rx1) * 0.5
    cy_px = (ry0 + ry1) * 0.5
    light = np.array([-0.38, -0.58, 0.72], dtype=np.float64)
    light /= np.linalg.norm(light)

    # 使用纯 NumPy 逐像素 Z-buffer 渲染，消除画家算法导致的三角面穿插伪影
    cbuf = np.array(img.crop((rx0, ry0, rx1, ry1)), dtype=np.uint8)
    zbuf = np.full((sbh, sbw), np.inf, dtype=np.float32)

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
        amb = 0.40 + 0.60 * ndotl

        ux = (cx_px - rx0) + flat[:, :, 0] * scale
        vy = (cy_px - ry0) - flat[:, :, 2] * scale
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
            ix1 = min(sbw, int(math.ceil(max(x_a, x_b, x_c))) + 1)
            iy0 = max(0, int(math.floor(min(y_a, y_b, y_c))))
            iy1 = min(sbh, int(math.ceil(max(y_a, y_b, y_c))) + 1)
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

    img.paste(Image.fromarray(cbuf), (rx0, ry0))


def render_form_preview_png(
    dut_ir: DutIR,
    result: FormShellResult,
    out_png: str | Path,
) -> str:
    """渲染 2x2 着色 3D 工程预览图（Light Studio CAD 统一视觉主题）。"""
    # Unified Light Studio CAD palette
    bg_canvas = (243, 245, 248)
    card_bg = (255, 255, 255)
    border_col = (212, 220, 230)
    hairline = (236, 240, 246)
    brand_blue = (29, 108, 224)
    text_pri = (24, 34, 48)
    text_sec = (78, 93, 114)
    text_mut = (100, 116, 139)

    col_bot = (71, 85, 105)     # 底壳 Deep Slate
    col_top = (75, 131, 214)    # 上壳/护框 Studio Steel-Blue
    col_pcb = (22, 163, 74)     # PCB Solder-Mask Emerald
    col_cmp = (120, 113, 108)   # 普通器件 Matte Ceramic Graphite
    col_hi = (234, 138, 28)     # 接口/排座/LED Signal Amber

    style_zh_map = {
        "robot": "机器人外壳",
        "open_frame": "开发板开放护框",
        "custom": "自由定制外壳",
        "handheld": "掌机外壳",
        "puck": "圆饼外壳",
    }
    style_zh = style_zh_map.get(result.style_or_mesh, result.style_or_mesh)
    is_open_frame = result.style_or_mesh == "open_frame"

    w, h = 1440, 960
    img = Image.new("RGB", (w, h), bg_canvas)
    draw = ImageDraw.Draw(img)
    f_header, f_title, f_body, f_mono, f_sm = _load_fonts()

    # Compute verification summary upfront for header pill and Panel 4
    vchecks = (result.verification or {}).get("checks", [])
    n_pass = sum(1 for c in vchecks if c.get("passed"))
    n_warn = sum(1 for c in vchecks if not c.get("passed") and c.get("severity") == "warning")
    n_err = sum(1 for c in vchecks if not c.get("passed") and c.get("severity") != "warning")

    # Top Header Bar (0, 0, w, 60)
    draw.rectangle([0, 0, w, 60], fill=card_bg)
    draw.line([(0, 60), (w, 60)], fill=border_col, width=1)
    draw.rectangle([0, 0, 5, 60], fill=brand_blue)

    title_txt = "JigCraft 工程装配预览"
    draw.text((22, 17), title_txt, fill=text_pri, font=f_header)
    tw_main = draw.textlength(title_txt, font=f_header)
    sub_txt = f"·  {dut_ir.project_name} ({dut_ir.outline.width_mm:.1f} × {dut_ir.outline.height_mm:.1f} mm)  ·  {style_zh}"
    draw.text((22 + tw_main + 12, 20), _fit_text(draw, sub_txt, f_body, 560), fill=text_sec, font=f_body)

    # Right side: status pill + 4 color legend swatches
    if result.ok:
        pill_bg, pill_bd, pill_fg = (233, 247, 238), (167, 221, 185), (21, 128, 61)
        pill_txt = f"PASS · {n_pass}/{len(vchecks)}" if vchecks else "PASS"
    else:
        pill_bg, pill_bd, pill_fg = (253, 236, 236), (242, 183, 183), (200, 30, 30)
        pill_txt = f"FAIL · {n_err} 错误" if n_err else "FAIL"
    pw = int(draw.textlength(pill_txt, font=f_sm)) + 24
    px1 = w - 20
    px0 = px1 - pw
    draw.rounded_rectangle([px0, 16, px1, 44], radius=14, fill=pill_bg, outline=pill_bd, width=1)
    draw.text((px0 + 12, 22), pill_txt, fill=pill_fg, font=f_sm)

    swatches = [
        (col_bot, "底壳"),
        (col_top, "护框" if is_open_frame else "上壳"),
        (col_pcb, "PCB"),
        (col_hi, "接口/排座"),
    ]
    sx_cur = px0 - 20
    for sc, sl in reversed(swatches):
        lw = int(draw.textlength(sl, font=f_sm))
        lx = sx_cur - lw
        draw.text((lx, 22), sl, fill=text_sec, font=f_sm)
        draw.rounded_rectangle([lx - 18, 24, lx - 6, 36], radius=3, fill=sc, outline=(180, 190, 204), width=1)
        sx_cur = lx - 32

    # Load meshes & separate regular vs highlighted interface components
    bot_mesh = trimesh.load(result.bottom_shell_stl, force="mesh")
    top_mesh = trimesh.load(result.top_shell_stl, force="mesh")
    pcb_mesh = _build_dut_pcb_mesh(dut_ir)
    pcb_t = float(dut_ir.outline.thickness_mm)

    hi_designators: set[str] = (
        {p.designator for p in result.ports}
        | {l.designator for l in result.leds}
        | {str(h.get("designator", "")) for h in result.header_cutouts}
        | {c.designator for c in dut_ir.components if getattr(c, "keepout_action", "") == "top_cutout"}
    )
    comp_std_meshes = []
    comp_hi_meshes = []
    for c in dut_ir.components:
        if c.bbox_mm is None:
            continue
        cm = _build_component_mesh(c.bbox_mm, c.side, pcb_t, c.height_mm)
        if c.designator in hi_designators:
            comp_hi_meshes.append(cm)
        else:
            comp_std_meshes.append(cm)
    comp_std_combined = trimesh.util.concatenate(comp_std_meshes) if comp_std_meshes else None
    comp_hi_combined = trimesh.util.concatenate(comp_hi_meshes) if comp_hi_meshes else None

    def _assemble_specs(
        bot_off: tuple[float, float, float] = (0.0, 0.0, 0.0),
        pcb_off: tuple[float, float, float] = (0.0, 0.0, 0.0),
        top_off: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> list[tuple[trimesh.Trimesh, tuple[int, int, int], tuple[float, float, float]]]:
        specs: list[tuple[trimesh.Trimesh, tuple[int, int, int], tuple[float, float, float]]] = [
            (bot_mesh, col_bot, bot_off),
            (pcb_mesh, col_pcb, pcb_off),
        ]
        if comp_std_combined is not None:
            specs.append((comp_std_combined, col_cmp, pcb_off))
        if comp_hi_combined is not None:
            specs.append((comp_hi_combined, col_hi, pcb_off))
        specs.append((top_mesh, col_top, top_off))
        return specs

    # 2x2 Card Grid geometry
    margin = 16
    gap = 14
    top_y = 74
    cw = (w - 2 * margin - gap) // 2
    ch = (h - top_y - margin - gap) // 2

    p1 = (margin, top_y, margin + cw, top_y + ch)
    p2 = (margin + cw + gap, top_y, w - margin, top_y + ch)
    p3 = (margin, top_y + ch + gap, margin + cw, h - margin)
    p4 = (margin + cw + gap, top_y + ch + gap, w - margin, h - margin)

    # Panel 1: 整机装配视图
    _render_meshes_into_box(img, draw, p1, _assemble_specs(), yaw_deg=35.0, pitch_deg=32.0)
    draw.text((p1[0] + 14, p1[1] + 10), "1. 整机装配视图", fill=text_pri, font=f_title)

    # Panel 2: 分层爆炸视图 (unified colors)
    _render_meshes_into_box(
        img,
        draw,
        p2,
        _assemble_specs(bot_off=(0.0, 0.0, -14.0), pcb_off=(0.0, 0.0, 0.0), top_off=(0.0, 0.0, 16.0)),
        yaw_deg=38.0,
        pitch_deg=26.0,
    )
    draw.text((p2[0] + 14, p2[1] + 10), "2. 分层爆炸视图", fill=text_pri, font=f_title)

    # Panel 3: 上下文自适应（翻模分型 / 开放护框侧视露高 / 闭合外壳顶面开窗俯视）
    if result.mold is not None:
        mb_mesh = trimesh.load(result.mold.mold_bottom_stl, force="mesh")
        mt_mesh = trimesh.load(result.mold.mold_top_stl, force="mesh")
        _render_meshes_into_box(
            img,
            draw,
            p3,
            [(mb_mesh, col_bot, (0.0, 0.0, -6.0)), (mt_mesh, col_top, (0.0, 0.0, 12.0))],
            yaw_deg=35.0,
            pitch_deg=30.0,
        )
        draw.text((p3[0] + 14, p3[1] + 10), "3. 两片式翻模分型视图", fill=text_pri, font=f_title)
    elif is_open_frame:
        _render_meshes_into_box(img, draw, p3, _assemble_specs(), yaw_deg=16.0, pitch_deg=11.0)
        draw.text((p3[0] + 14, p3[1] + 10), "3. 侧视端口与排座露高视图", fill=text_pri, font=f_title)
    else:
        _render_meshes_into_box(img, draw, p3, _assemble_specs(), yaw_deg=0.0, pitch_deg=88.0)
        draw.text((p3[0] + 14, p3[1] + 10), "3. 顶面开窗对位俯视图", fill=text_pri, font=f_title)

    # Panel 4: 工程门禁与结构摘要 (2-column hairline key-value table)
    draw.rounded_rectangle([p4[0], p4[1], p4[2], p4[3]], radius=10, fill=card_bg, outline=border_col, width=1)
    draw.text((p4[0] + 14, p4[1] + 10), "4. 工程门禁与结构摘要", fill=text_pri, font=f_title)
    draw.line([(p4[0] + 12, p4[1] + 38), (p4[2] - 12, p4[1] + 38)], fill=border_col, width=1)

    ok_fg = (21, 128, 61)
    err_fg = (200, 30, 30)
    warn_fg = (180, 83, 9)

    ports_str = "、".join(f"{p.designator}({p.edge})" for p in result.ports) or "无"
    headers_str = (
        "全顶开放 (排针/排母免遮挡)"
        if is_open_frame
        else ("、".join(str(hc.get("designator", "")) for hc in result.header_cutouts if hc.get("designator")) or "无")
    )
    leds_str = (
        "开放护框免开孔"
        if is_open_frame
        else ("、".join(l.designator for l in result.leds) or "无")
    )

    gate_summary = (
        f"PASS · {n_pass}/{len(vchecks)} 项通过 ({n_warn} 告警)"
        if (result.ok and vchecks)
        else ("PASS" if result.ok else f"FAIL · {n_err} 项错误 ({n_warn} 告警)")
    )
    rows: list[tuple[str, str, tuple[int, int, int]]] = [
        ("门禁结论", gate_summary, ok_fg if result.ok else (err_fg if n_err else warn_fg)),
        ("外观模式", f"{result.mode} / {result.style_or_mesh} (缩放 {result.scale_factor:.3f}×)", text_pri),
        ("外形尺寸", f"{result.outer_extents_mm[0]:.1f} × {result.outer_extents_mm[1]:.1f} × {result.outer_extents_mm[2]:.1f} mm", text_pri),
        ("分型与定位", f"Z = {result.parting_z_mm:.2f} mm · 定位特征 {len(result.alignment_pins_mm)} 处", text_pri),
        ("3D 干涉体积", f"{result.total_interference_volume_mm3:.4f} mm³ (目标 = 0.0000)", ok_fg if result.total_interference_volume_mm3 == 0.0 else err_fg),
        ("侧边接口开孔", ports_str, brand_blue if result.ports else text_mut),
        ("顶面排座开窗", headers_str, (109, 40, 217) if (is_open_frame or result.header_cutouts) else text_mut),
        ("LED 导光窗", leds_str, (180, 83, 9) if (not is_open_frame and result.leds) else text_mut),
    ]
    for pq in result.parts:
        if pq.name == "bottom_shell":
            lbl = "底壳网格"
        elif pq.name == "top_shell":
            lbl = "护框网格" if is_open_frame else "上壳网格"
        else:
            lbl = pq.name
        rows.append(
            (
                lbl,
                f"水密={'是' if pq.is_watertight else '否'} · {pq.volume_mm3:,.1f} mm³ · {pq.triangle_count:,} tris",
                text_sec if pq.is_watertight else err_fg,
            )
        )
    if result.mold is not None:
        m_ok = result.mold.mold_bottom_watertight and result.mold.mold_top_watertight
        rows.append(
            (
                "翻模模具",
                f"目标={result.mold.target} · 下模水密={'是' if result.mold.mold_bottom_watertight else '否'} · 上模水密={'是' if result.mold.mold_top_watertight else '否'} · 定位键 {len(result.mold.registration_keys_mm)}",
                ok_fg if m_ok else err_fg,
            )
        )

    avail_h = (p4[3] - 12) - (p4[1] + 44)
    row_h = min(33, max(24, avail_h // max(1, len(rows))))
    key_x = p4[0] + 18
    val_x = p4[0] + 148
    val_max_w = (p4[2] - 18) - val_x
    ry = p4[1] + 44
    for idx, (k_txt, v_txt, v_col) in enumerate(rows):
        if ry + row_h > p4[3] - 6:
            break
        ty = ry + (row_h - 16) // 2
        draw.text((key_x, ty), k_txt, fill=text_sec, font=f_body)
        use_font = f_mono if k_txt == "外形尺寸" else f_body
        draw.text((val_x, ty), _fit_text(draw, v_txt, use_font, val_max_w), fill=v_col, font=use_font)
        if idx < len(rows) - 1:
            draw.line([(p4[0] + 14, ry + row_h), (p4[2] - 14, ry + row_h)], fill=hairline, width=1)
        ry += row_h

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

    if p.render_preview_png:
        _tick("render", 85, "正在渲染预览图、装配爆炸图与机械 BOM…")
        res.preview_png = render_form_preview_png(dut_ir, res, out_dir / "form_preview.png")
    else:
        _tick("render", 85, "正在生成机械 BOM 与 3D 交付件…")
        res.preview_png = None

    # v0.8.0: 按需输出装配爆炸图，始终输出机械结构 BOM（Markdown + SA-04 公式中和 CSV）
    try:
        from jigcraft.cad.shell_features import generate_mechanical_bom

        bm_e = trimesh.load(res.bottom_shell_stl, force="mesh")
        tm_e = trimesh.load(res.top_shell_stl, force="mesh")
        bom_parts: list[tuple[str, trimesh.Trimesh]] = [
            ("bottom_shell", bm_e),
            ("top_shell", tm_e),
        ]
        door_e = None
        if res.battery_door_stl and Path(res.battery_door_stl).exists():
            door_e = trimesh.load(res.battery_door_stl, force="mesh")
            bom_parts.append(("battery_door", door_e))

        if p.render_exploded_png:
            from jigcraft.cad.interference import _build_dut_pcb_mesh
            from jigcraft.cad.shell_features import render_exploded_view_png

            pcb_e = _build_dut_pcb_mesh(dut_ir)
            pcb_t_e = float(dut_ir.outline.thickness_mm)
            hi_des_e: set[str] = (
                {pt.designator for pt in res.ports}
                | {ld.designator for ld in res.leds}
                | {str(hc.get("designator", "")) for hc in res.header_cutouts}
                | {c.designator for c in dut_ir.components if getattr(c, "keepout_action", "") == "top_cutout"}
            )
            comp_std_e = [
                _build_component_mesh(c.bbox_mm, c.side, pcb_t_e, c.height_mm)
                for c in dut_ir.components
                if c.bbox_mm is not None and c.designator not in hi_des_e
            ]
            comp_hi_e = [
                _build_component_mesh(c.bbox_mm, c.side, pcb_t_e, c.height_mm)
                for c in dut_ir.components
                if c.bbox_mm is not None and c.designator in hi_des_e
            ]
            exp_parts: list[tuple[str, trimesh.Trimesh, tuple[int, int, int], float]] = [
                ("底壳 (Bottom)", bm_e, (71, 85, 105), -25.0),
                ("PCB (DUT)", pcb_e, (22, 163, 74), 0.0),
            ]
            if comp_std_e:
                exp_parts.append(("器件 (Std)", trimesh.util.concatenate(comp_std_e), (120, 113, 108), 0.0))
            if comp_hi_e:
                exp_parts.append(("接口/排座", trimesh.util.concatenate(comp_hi_e), (234, 138, 28), 0.0))
            exp_parts.append(("护框 (Frame)" if res.style_or_mesh == "open_frame" else "顶盖 (Top)", tm_e, (75, 131, 214), 25.0))
            if door_e is not None:
                exp_parts.append(("电池仓盖", door_e, (234, 138, 28), -45.0))
            res.exploded_view_png = render_exploded_view_png(exp_parts, out_dir / "exploded_view.png")
        else:
            res.exploded_view_png = None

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
