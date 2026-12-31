"""产线级外壳结构特征插件库（零新增依赖，纯 build123d + shapely + trimesh + PIL）。

借鉴 YAPP_Box 与 ISO 3601 密封槽标准，提供以下独立按需开关（全部默认关闭）：
1. 散热格栅（百叶 louver / 蜂窝 hex），自动避开螺丝柱/开窗/LED；
2. LED 导光柱通道（light_tubes），含内侧遮光防串光筒与可选薄透镜层；
3. 顶盖文字 / 单色 SVG 折线凹刻（engrave_depth <= 0.45 * lid_thickness）；
4. 可拆滑轨电池仓盖（battery_door），返回底壳切口与独立仓门实体；
5. ISO 3601 轴向矩形 O-Ring 密封槽（默认 1.5mm 线径 / 20% 压紧率，计算填满率）；
6. 装配爆炸图渲染（exploded_view.png）与防注入机械 BOM（mechanical_bom.md / .csv）。
"""

from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any, Literal

import build123d as bd
import numpy as np
import trimesh
from build123d import Align, BuildPart, Locations, Mode
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Polygon as ShapelyPolygon, box as sbox

from jigcraft.ir.models import DutIR


def _csv_safe_cell(val: Any) -> str:
    """SA-04: 中和 CSV 公式注入字符 (=, +, -, @, \\t, \\r)。"""
    s = str(val if val is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _load_cjk_font(size: int = 13) -> Any:
    for p in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _in_avoid_zones(cx: float, cy: float, half_w: float, half_h: float, avoid_boxes: list[tuple[float, float, float, float]]) -> bool:
    for ax0, ay0, ax1, ay1 in avoid_boxes:
        if cx + half_w > ax0 and cx - half_w < ax1 and cy + half_h > ay0 and cy - half_h < ay1:
            return True
    return False


def apply_vent_grille(
    top_part: bd.Part,
    dut_ir: DutIR,
    z_ceil: float,
    z_top: float,
    *,
    avoid_zones: list[tuple[float, float, float, float]] | None = None,
    pattern: Literal["louver", "hex"] = "louver",
) -> tuple[bd.Part, dict[str, Any]]:
    """在顶盖功率器件/MCU 安全区域生成散热格栅（百叶或蜂窝阵列）。"""
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    power_comps = [c for c in dut_ir.components if c.semantic_role == "power" and c.bbox_mm is not None]
    if power_comps:
        tc = power_comps[0]
        assert tc.bbox_mm is not None
        vcx = (tc.bbox_mm[0] + tc.bbox_mm[2]) * 0.5
        vcy = (tc.bbox_mm[1] + tc.bbox_mm[3]) * 0.5
        vw = min(max(12.0, (tc.bbox_mm[2] - tc.bbox_mm[0]) * 1.4), max(12.0, (d_max_x - d_min_x) * 0.5))
        vh = min(max(8.0, (tc.bbox_mm[3] - tc.bbox_mm[1]) * 1.4), max(8.0, (d_max_y - d_min_y) * 0.45))
    else:
        vcx = (d_min_x + d_max_x) * 0.5
        vcy = (d_min_y + d_max_y) * 0.5
        vw = max(10.0, (d_max_x - d_min_x) * 0.42)
        vh = max(8.0, (d_max_y - d_min_y) * 0.35)

    # 限制在板框安全内缩区
    safe_x0, safe_x1 = d_min_x + 5.0, d_max_x - 5.0
    safe_y0, safe_y1 = d_min_y + 5.0, d_max_y - 5.0
    if safe_x1 <= safe_x0 + 4.0 or safe_y1 <= safe_y0 + 4.0:
        return top_part, {"enabled": True, "pattern": pattern, "slot_count": 0, "skipped": "board_too_small"}

    x0 = max(safe_x0, vcx - vw * 0.5)
    x1 = min(safe_x1, vcx + vw * 0.5)
    y0 = max(safe_y0, vcy - vh * 0.5)
    y1 = min(safe_y1, vcy + vh * 0.5)
    cut_z0 = z_ceil - 0.5
    cut_h = max(1.0, (z_top - z_ceil) + 1.0)
    avoid = list(avoid_zones or [])

    cutters: list[bd.Part] = []
    if pattern == "hex":
        r = 1.6
        dx = r * 3.1
        dy = r * 2.2
        row = 0
        yy = y0 + r
        while yy + r <= y1:
            offset = (dx * 0.5) if (row % 2 == 1) else 0.0
            xx = x0 + r + offset
            while xx + r <= x1:
                if not _in_avoid_zones(xx, yy, r + 0.6, r + 0.6, avoid):
                    with BuildPart() as cp:
                        with Locations((xx, yy, cut_z0)):
                            bd.RegularPolygon(r, side_count=6, mode=Mode.ADD)
                            bd.extrude(amount=cut_h)
                    cutters.append(cp.part)
                xx += dx
            yy += dy
            row += 1
    else:
        slot_w = max(4.0, min(14.0, (x1 - x0)))
        slot_h = 1.5
        pitch_y = 3.2
        cx = (x0 + x1) * 0.5
        yy = y0 + slot_h
        while yy + slot_h <= y1:
            if not _in_avoid_zones(cx, yy, slot_w * 0.5 + 0.8, slot_h * 0.5 + 0.8, avoid):
                with BuildPart() as cp:
                    with Locations((cx, yy, cut_z0)):
                        bd.Box(slot_w, slot_h, cut_h, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
                cutters.append(cp.part)
            yy += pitch_y

    if not cutters:
        return top_part, {"enabled": True, "pattern": pattern, "slot_count": 0}
    cur = top_part
    applied = 0
    for c in cutters:
        try:
            cur = cur - c
            applied += 1
        except Exception:
            continue
    return cur, {"enabled": True, "pattern": pattern, "slot_count": applied}


def apply_led_light_tubes(
    top_part: bd.Part,
    dut_ir: DutIR,
    z_ceil: float,
    z_top: float,
    *,
    dia_mm: float = 2.4,
    lens_mm: float = 0.4,
) -> tuple[bd.Part, list[dict[str, Any]]]:
    """根据 semantic_role=='led' 自动在顶盖添加导光孔与防串光内遮光筒。"""
    leds = [c for c in dut_ir.components if c.semantic_role == "led" and c.side == "top"]
    if not leds:
        return top_part, []
    lid_t = max(1.0, z_top - z_ceil)
    lens = max(0.0, min(float(lens_mm), lid_t * 0.35))
    r_in = max(0.6, float(dia_mm) * 0.5)
    r_out = r_in + 0.9
    cur = top_part
    meta: list[dict[str, Any]] = []
    for led in leds[:12]:
        lx, ly = float(led.x_mm), float(led.y_mm)
        led_top_z = float(dut_ir.outline.thickness_mm) + float(led.height_mm)
        sleeve_z0 = min(z_ceil, led_top_z + 0.8)
        sleeve_h = max(0.8, z_ceil - sleeve_z0 + 0.3)
        try:
            if sleeve_h > 0.4 and sleeve_z0 < z_ceil:
                with BuildPart() as sleeve:
                    with Locations((lx, ly, sleeve_z0)):
                        bd.Cylinder(
                            radius=r_out,
                            height=sleeve_h,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.ADD,
                        )
                        bd.Cylinder(
                            radius=r_in,
                            height=sleeve_h + 0.2,
                            align=(Align.CENTER, Align.CENTER, Align.MIN),
                            mode=Mode.SUBTRACT,
                        )
                cur = cur + sleeve.part
            hole_z0 = z_ceil - 0.5
            hole_h = max(0.5, (z_top - lens) - hole_z0)
            with BuildPart() as hole:
                with Locations((lx, ly, hole_z0)):
                    bd.Cylinder(
                        radius=r_in,
                        height=hole_h,
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                        mode=Mode.ADD,
                    )
            cur = cur - hole.part
            meta.append(
                {
                    "designator": led.designator,
                    "x_mm": round(lx, 2),
                    "y_mm": round(ly, 2),
                    "dia_mm": round(r_in * 2.0, 2),
                    "lens_mm": round(lens, 2),
                    "baffle_bottom_z_mm": round(sleeve_z0, 2),
                }
            )
        except Exception:
            continue
    return cur, meta


def apply_engrave_feature(
    top_part: bd.Part,
    text: str,
    svg_polylines: list[list[tuple[float, float]]] | None,
    z_ceil: float,
    z_top: float,
    *,
    safe_center: tuple[float, float] = (0.0, 0.0),
    depth_mm: float = 0.4,
    max_width_mm: float = 28.0,
) -> tuple[bd.Part, dict[str, Any]]:
    """在顶盖平坦表面凹刻文字或简单单色 SVG 折线（深度 <= 0.45 * lid_thickness）。"""
    lid_t = max(1.0, z_top - z_ceil)
    d = max(0.15, min(float(depth_mm), lid_t * 0.45))
    cur = top_part
    cx, cy = safe_center
    applied_items: list[str] = []

    clean_text = (text or "").strip()[:20]
    if clean_text:
        try:
            font_sz = max(3.6, min(6.5, (max_width_mm / max(len(clean_text), 1)) * 1.35))
            with BuildPart() as txt_cut:
                with Locations((cx, cy, z_top - d)):
                    bd.Text(clean_text, font_size=font_sz, align=(Align.CENTER, Align.CENTER))
                    bd.extrude(amount=d + 0.4)
            cur = cur - txt_cut.part
            applied_items.append(f"text:{clean_text}")
        except Exception:
            pass

    if svg_polylines:
        stroke_w = 0.8
        for poly in svg_polylines[:16]:
            if len(poly) < 2:
                continue
            for i in range(len(poly) - 1):
                x0, y0 = float(poly[i][0]), float(poly[i][1])
                x1, y1 = float(poly[i + 1][0]), float(poly[i + 1][1])
                seg_len = math.hypot(x1 - x0, y1 - y0)
                if seg_len < 0.2:
                    continue
                ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
                mx, my = (x0 + x1) * 0.5 + cx, (y0 + y1) * 0.5 + cy
                try:
                    with BuildPart() as seg_cut:
                        with Locations((mx, my, z_top - d)):
                            with bd.Locations(bd.Rotation(0, 0, ang)):
                                bd.Box(
                                    seg_len + stroke_w * 0.4,
                                    stroke_w,
                                    d + 0.4,
                                    align=(Align.CENTER, Align.CENTER, Align.MIN),
                                    mode=Mode.ADD,
                                )
                    cur = cur - seg_cut.part
                except Exception:
                    continue
        applied_items.append(f"svg_paths:{len(svg_polylines)}")

    return cur, {"enabled": bool(applied_items), "depth_mm": round(d, 2), "items": applied_items}


def apply_battery_door(
    bottom_part: bd.Part,
    dut_ir: DutIR,
    z_bot: float,
    wall_mm: float,
    *,
    door_width_mm: float = 32.0,
    door_height_mm: float = 22.0,
    clearance_mm: float = 0.25,
) -> tuple[bd.Part, bd.Part | None, dict[str, Any]]:
    """在底壳开设带双侧滑轨的电池仓口，并返回匹配的可拆滑盖实体。"""
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    bw = d_max_x - d_min_x
    bh = d_max_y - d_min_y
    dw = max(10.0, min(float(door_width_mm), bw * 0.72))
    dh = max(10.0, min(float(door_height_mm), bh * 0.68))
    cx = (d_min_x + d_max_x) * 0.5
    cy = (d_min_y + d_max_y) * 0.5
    floor_t = max(2.0, float(wall_mm))

    try:
        # 1. 底壳切口 + 滑轨凹槽
        with BuildPart() as opening:
            with Locations((cx, cy, z_bot - 0.3)):
                bd.Box(dw, dh, floor_t + 0.8, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
            # 两侧滑轨限位肩部
            with Locations((cx, cy, z_bot + floor_t * 0.45)):
                bd.Box(dw, dh + 2.4, floor_t * 0.65, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
        bottom_cut = bottom_part - opening.part

        # 2. 独立电池仓盖（含 0.25mm 装配公差与指抠槽）
        door_w_fit = dw - 2.0 * clearance_mm
        door_h_fit = dh - 2.0 * clearance_mm
        door_t = max(1.2, floor_t * 0.55)
        with BuildPart() as door_bp:
            with Locations((cx, cy, z_bot)):
                bd.Box(door_w_fit, door_h_fit, door_t, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
            # 两侧滑动舌片
            with Locations((cx, cy, z_bot + door_t * 0.75)):
                bd.Box(door_w_fit - 1.2, door_h_fit + 1.6, 0.65, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.ADD)
            # 外表面防滑指抠凹槽
            with Locations((cx - door_w_fit * 0.3, cy, z_bot - 0.1)):
                bd.Box(3.0, min(10.0, door_h_fit * 0.45), 0.5, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)
        return bottom_cut, door_bp.part, {
            "enabled": True,
            "width_mm": round(dw, 2),
            "height_mm": round(dh, 2),
            "clearance_mm": clearance_mm,
        }
    except Exception as exc:
        return bottom_part, None, {"enabled": False, "error": str(exc)}


def apply_oring_seal_groove(
    bottom_part: bd.Part,
    top_part: bd.Part,
    flange_poly: ShapelyPolygon,
    z_split: float,
    *,
    cs_mm: float = 1.5,
    compression_pct: float = 20.0,
) -> tuple[bd.Part, bd.Part, dict[str, Any]]:
    """基于 build123d + shapely 生成 ISO 3601 轴向矩形 O-Ring 密封槽（零新增依赖）。"""
    cs = max(0.8, min(3.0, float(cs_mm)))
    comp = max(10.0, min(35.0, float(compression_pct))) / 100.0
    groove_depth = round(cs * (1.0 - comp), 3)  # 1.5mm @ 20% -> 1.20mm
    groove_width = round(cs * 1.33, 3)  # ISO 3601 推荐矩形槽宽 ~1.33*CS -> 2.00mm
    oring_area = math.pi * (cs * 0.5) ** 2
    gland_area = groove_width * groove_depth
    fill_ratio = round(oring_area / max(gland_area, 1e-6), 4)

    # 沿合模面外缘内缩中心线构造闭合环形槽
    center_offset = max(1.1, groove_width * 0.5 + 0.55)
    outer_ring = flange_poly.buffer(-(center_offset - groove_width * 0.5))
    inner_ring = flange_poly.buffer(-(center_offset + groove_width * 0.5))
    if outer_ring.is_empty or inner_ring.is_empty:
        return bottom_part, top_part, {"enabled": False, "reason": "flange_too_narrow"}
    ring_poly = outer_ring.difference(inner_ring)
    if ring_poly.is_empty:
        return bottom_part, top_part, {"enabled": False, "reason": "empty_groove_ring"}
    if hasattr(ring_poly, "geoms"):
        ring_poly = max(ring_poly.geoms, key=lambda g: g.area)

    ext_pts = [(float(x), float(y)) for x, y in ring_poly.exterior.coords[:-1]]
    if len(ext_pts) < 3:
        return bottom_part, top_part, {"enabled": False, "reason": "invalid_ring"}

    try:
        with BuildPart() as groove_bp:
            with bd.BuildSketch(bd.Plane.XY.offset(z_split - groove_depth)):
                bd.Polygon(ext_pts, align=None)
                for hole in ring_poly.interiors:
                    h_pts = [(float(x), float(y)) for x, y in hole.coords[:-1]]
                    if len(h_pts) >= 3:
                        bd.Polygon(h_pts, align=None, mode=Mode.SUBTRACT)
            bd.extrude(amount=groove_depth + 0.15)
        bottom_grooved = bottom_part - groove_bp.part
        mid_line = flange_poly.buffer(-center_offset)
        perimeter_mm = float(mid_line.exterior.length) if not mid_line.is_empty else float(flange_poly.exterior.length)
        rec_id_mm = round(max(4.0, (perimeter_mm / math.pi) - cs), 1)
        return bottom_grooved, top_part, {
            "enabled": True,
            "standard": "ISO 3601 (axial rectangular)",
            "oring_cs_mm": cs,
            "compression_pct": round(comp * 100.0, 1),
            "groove_width_mm": groove_width,
            "groove_depth_mm": groove_depth,
            "fill_ratio": fill_ratio,
            "oring_perimeter_mm": round(perimeter_mm, 2),
            "recommended_oring_id_mm": rec_id_mm,
        }
    except Exception as exc:
        return bottom_part, top_part, {"enabled": False, "error": str(exc)}


def _project_mesh_panel(
    draw: ImageDraw.ImageDraw,
    items: list[tuple[str, trimesh.Trimesh, tuple[int, int, int], float]],
    box: tuple[int, int, int, int],
    *,
    elev_deg: float,
    azim_deg: float,
    title: str,
    font: Any,
) -> None:
    x0, y0, x1, y1 = box
    # Light Studio CAD card & inner stage
    draw.rounded_rectangle([x0, y0, x1, y1], radius=10, fill=(255, 255, 255), outline=(212, 220, 230), width=1)
    draw.text((x0 + 14, y0 + 10), title, fill=(24, 34, 48), font=font)
    sx0, sy0, sx1, sy1 = x0 + 10, y0 + 36, x1 - 10, y1 - 10
    draw.rounded_rectangle([sx0, sy0, sx1, sy1], radius=7, fill=(247, 249, 252), outline=(228, 234, 242), width=1)

    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    cam_dir = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)], dtype=float)
    up = np.array([0.0, 0.0, 1.0], dtype=float)
    right = np.cross(up, cam_dir)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0], dtype=float)
    else:
        right /= np.linalg.norm(right)
    true_up = np.cross(cam_dir, right)

    all_verts = []
    transformed: list[tuple[trimesh.Trimesh, np.ndarray, tuple[int, int, int]]] = []
    for _, mesh, color, z_shift in items:
        if mesh is None or mesh.is_empty or len(mesh.faces) == 0:
            continue
        m = mesh.copy()
        m.apply_translation([0.0, 0.0, z_shift])
        v = np.asarray(m.vertices, dtype=float)
        all_verts.append(v)
        transformed.append((m, v, color))

    if not all_verts:
        return
    # Bounding-box midpoint centering in projected 2D space (prevents vertex-count bias & clipping)
    stacked = np.vstack(all_verts)
    proj_x = stacked @ right
    proj_y = stacked @ true_up
    mid_x = 0.5 * (float(proj_x.min()) + float(proj_x.max()))
    mid_y = 0.5 * (float(proj_y.min()) + float(proj_y.max()))
    span_x = max(1e-3, float(proj_x.max() - proj_x.min()))
    span_y = max(1e-3, float(proj_y.max() - proj_y.min()))
    inner_w = max(10, sx1 - sx0 - 16)
    inner_h = max(10, sy1 - sy0 - 16)
    scale = min((inner_w * 0.84) / span_x, (inner_h * 0.84) / span_y)
    cx_px = (sx0 + sx1) * 0.5
    cy_px = (sy0 + sy1) * 0.5

    tris_to_draw: list[tuple[float, list[tuple[float, float]], tuple[int, int, int]]] = []
    light = np.array([0.45, -0.35, 0.82], dtype=float)
    light /= np.linalg.norm(light)
    for m, v, base_rgb in transformed:
        faces = np.asarray(m.faces)
        px = cx_px + (v @ right - mid_x) * scale
        py = cy_px - (v @ true_up - mid_y) * scale
        pz = v @ cam_dir
        v0, v1, v2 = v[faces[:, 0]], v[faces[:, 1]], v[faces[:, 2]]
        n = np.cross(v1 - v0, v2 - v0)
        n_len = np.linalg.norm(n, axis=1, keepdims=True)
        n_unit = np.divide(n, np.maximum(n_len, 1e-9))
        shade = 0.44 + 0.56 * np.abs(n_unit @ light)
        depth = (pz[faces[:, 0]] + pz[faces[:, 1]] + pz[faces[:, 2]]) / 3.0
        for i in range(len(faces)):
            f = faces[i]
            s = float(shade[i])
            col = (
                min(255, int(base_rgb[0] * s)),
                min(255, int(base_rgb[1] * s)),
                min(255, int(base_rgb[2] * s)),
            )
            tris_to_draw.append(
                (float(depth[i]), [(float(px[f[0]]), float(py[f[0]])), (float(px[f[1]]), float(py[f[1]])), (float(px[f[2]]), float(py[f[2]]))], col)
            )
    tris_to_draw.sort(key=lambda t: t[0])
    for _, poly, col in tris_to_draw:
        draw.polygon(poly, fill=col)


def render_exploded_view_png(
    parts: list[tuple[str, trimesh.Trimesh, tuple[int, int, int], float]],
    out_path: str | Path,
    *,
    title: str = "JigCraft 装配爆炸图 (Exploded View)",
) -> str:
    """渲染双视角（等轴测 + 侧视）Z 轴分层装配爆炸图（Light Studio CAD 统一视觉主题）。"""
    w, h = 1120, 520
    img = Image.new("RGB", (w, h), (243, 245, 248))
    draw = ImageDraw.Draw(img)
    font_t = _load_cjk_font(17)
    font_b = _load_cjk_font(13)

    draw.rectangle([0, 0, w, 52], fill=(255, 255, 255))
    draw.line([(0, 52), (w, 52)], fill=(212, 220, 230), width=1)
    draw.rectangle([0, 0, 5, 52], fill=(29, 108, 224))
    draw.text((20, 14), title, fill=(24, 34, 48), font=font_t)

    _project_mesh_panel(draw, parts, (16, 66, 660, h - 16), elev_deg=26, azim_deg=-38, title="1. 等轴测爆炸视图 (Isometric)", font=font_b)
    _project_mesh_panel(draw, parts, (674, 66, w - 16, h - 16), elev_deg=6, azim_deg=0, title="2. 侧视层叠间隙 (Side Elevation)", font=font_b)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return str(out)


def generate_mechanical_bom(
    dut_ir: DutIR,
    fastener_type: str,
    feature_meta: dict[str, Any],
    parts_meshes: list[tuple[str, trimesh.Trimesh]],
    out_dir: str | Path,
    *,
    material_density_g_cm3: float = 1.24,  # PLA ~ 1.24 g/cm^3
) -> tuple[str, str, list[dict[str, Any]]]:
    """输出机械结构 BOM（Markdown 与 SA-04 公式中和 CSV）。"""
    rows: list[dict[str, Any]] = []
    for name, mesh in parts_meshes:
        if mesh is None or mesh.is_empty:
            continue
        vol_cm3 = round(abs(float(mesh.volume)) / 1000.0, 2)
        mass_g = round(vol_cm3 * material_density_g_cm3, 1)
        rows.append(
            {
                "item": name,
                "category": "3D打印结构件",
                "spec": f"PLA/PETG ({vol_cm3} cm³)",
                "qty": 1,
                "est_mass_g": mass_g,
                "notes": "建议 0.2mm 层高 / 20% 填充",
            }
        )

    hole_cnt = max(4, len(dut_ir.mounting_holes)) if fastener_type in ("m2_insert", "m3_screw") else len(dut_ir.mounting_holes)
    if fastener_type == "m2_insert":
        rows.append({"item": "M2 热熔滚花螺母", "category": "紧固件", "spec": "M2×OD3.2×L3.0", "qty": hole_cnt, "est_mass_g": round(hole_cnt * 0.2, 1), "notes": "下壳螺柱热压"})
        rows.append({"item": "M2 内六角杯头螺丝", "category": "紧固件", "spec": "M2×10mm 304不锈钢", "qty": hole_cnt, "est_mass_g": round(hole_cnt * 0.3, 1), "notes": "上下壳锁紧"})
    elif fastener_type == "m3_screw":
        rows.append({"item": "M3 自攻/机牙螺丝", "category": "紧固件", "spec": "M3×12mm", "qty": hole_cnt, "est_mass_g": round(hole_cnt * 0.7, 1), "notes": "上下壳锁紧"})

    oring = feature_meta.get("oring") or {}
    if oring.get("enabled"):
        rows.append(
            {
                "item": "硅胶 O-Ring 密封圈",
                "category": "密封件",
                "spec": f"CS={oring.get('oring_cs_mm')}mm / ID≈{oring.get('recommended_oring_id_mm')}mm",
                "qty": 1,
                "est_mass_g": 1.2,
                "notes": f"ISO 3601 压缩率 {oring.get('compression_pct')}%",
            }
        )

    leds = feature_meta.get("led_light_tubes") or []
    if leds:
        rows.append(
            {
                "item": "导光柱（可选）",
                "category": "光学件",
                "spec": f"Ø{leds[0].get('dia_mm', 2.4)}mm 透明亚克力",
                "qty": len(leds),
                "est_mass_g": round(len(leds) * 0.1, 1),
                "notes": "匹配顶盖导光孔与遮光筒",
            }
        )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / "mechanical_bom.md"
    csv_path = out / "mechanical_bom.csv"

    md_lines = [
        f"# 机械结构 BOM — {dut_ir.project_name}",
        "",
        "| 物料名称 | 类别 | 规格参数 | 数量 | 预估重量(g) | 备注 |",
        "| :--- | :--- | :--- | :---: | :---: | :--- |",
    ]
    for r in rows:
        md_lines.append(f"| {r['item']} | {r['category']} | {r['spec']} | {r['qty']} | {r['est_mass_g']} | {r['notes']} |")
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["item", "category", "spec", "qty", "est_mass_g", "notes"])
    for r in rows:
        writer.writerow([_csv_safe_cell(r[k]) for k in ("item", "category", "spec", "qty", "est_mass_g", "notes")])
    csv_path.write_text(buf.getvalue(), encoding="utf-8-sig", newline="")

    return str(md_path), str(csv_path), rows
