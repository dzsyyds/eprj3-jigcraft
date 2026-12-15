"""基于 build123d (OpenCASCADE B-Rep 核) 的参数化 3D 治具与外壳生成器。

融合 NingZiXi/mason 与 mmalecki/pcb-jigify 的工程实践：
- 退化顶点清洗，避免 OCC Polyline 崩溃
- 3D 打印配合公差 (pcb_fit=0.20mm) + 对称手指取放缺口
- 底面器件让位槽 + 探针导向通孔 + 四角 M3 锁紧孔
- 顶面高器件避让压板 / 边沿接口开孔外壳
- 显式 STL 网格公差 (0.01mm) 与可选倒角异常兜底
"""

from __future__ import annotations

import re
from pathlib import Path

import build123d as bd
import trimesh
from build123d import (
    Axis,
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
    chamfer,
    export_step,
    export_stl,
    extrude,
    make_face,
)
from pydantic import BaseModel
from shapely.geometry import Polygon as ShapelyPolygon

from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan

_EDGE_CONNECTOR_RE = re.compile(r"TYPE[-_]?C|USB|PH2|B2B[-_]?PH|SLIDE|MSK12C02", re.I)


class JigParams(BaseModel):
    """3D 治具与外壳参数配置（全部单位 mm）。"""

    margin_mm: float = 8.0
    pcb_fit_mm: float = 0.20
    tray_base_thickness_mm: float = 4.0
    corner_fillet_mm: float = 3.0
    mounting_hole_dia_mm: float = 3.2
    probe_guide_clearance_mm: float = 0.25
    finger_notch_width_mm: float = 10.0
    finger_notch_depth_mm: float = 4.0
    enclosure_mode: bool = False
    enclosure_inner_height_mm: float | None = None
    wall_thickness_mm: float = 2.0
    lid_thickness_mm: float = 2.5


class CadBuildResult(BaseModel):
    """3D CAD 生成产物路径与几何参数汇总。"""

    tray_step: str
    lid_step: str
    assembly_step: str
    tray_stl: str
    lid_stl: str
    tray_3mf: str
    lid_3mf: str
    inner_height_mm: float
    cavity_ceiling_z_mm: float
    corner_holes_mm: list[tuple[float, float]]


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


def _extrude_polygon_2d(pts: list[tuple[float, float]], z_bot: float, z_top: float) -> bd.Part:
    cleaned = _clean_pts(pts)
    height = z_top - z_bot
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(z_bot)):
            with BuildLine():
                Polyline(*[bd.Vector(x, y, 0) for x, y in cleaned], close=True)
            make_face()
        extrude(amount=height)
    return p.part


def _corner_holes(dut_ir: DutIR, margin_mm: float) -> list[tuple[float, float]]:
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = d_min_x - margin_mm
    c_min_y = d_min_y - margin_mm
    c_max_x = d_max_x + margin_mm
    c_max_y = d_max_y + margin_mm
    return [
        (round(c_min_x + 4.0, 4), round(c_min_y + 4.0, 4)),
        (round(c_max_x - 4.0, 4), round(c_min_y + 4.0, 4)),
        (round(c_max_x - 4.0, 4), round(c_max_y - 4.0, 4)),
        (round(c_min_x + 4.0, 4), round(c_max_y - 4.0, 4)),
    ]


def build_tray(dut_ir: DutIR, probe_plan: ProbePlan, params: JigParams) -> bd.Part:
    """构建下定位托盘 (Tray + 探针导向孔 + 手指缺口 + 四角 M3 孔)。"""
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = d_min_x - params.margin_mm
    c_min_y = d_min_y - params.margin_mm
    c_max_x = d_max_x + params.margin_mm
    c_max_y = d_max_y + params.margin_mm
    cx = (c_min_x + c_max_x) / 2.0
    cy = (c_min_y + c_max_y) / 2.0
    cw = c_max_x - c_min_x
    ch = c_max_y - c_min_y
    recess_depth = dut_ir.outline.thickness_mm
    total_h = params.tray_base_thickness_mm + recess_depth

    with BuildPart() as tray:
        # 1. 外扩圆角底座 (Z: -tray_base_thickness_mm .. +recess_depth)
        with BuildSketch(Plane.XY.offset(-params.tray_base_thickness_mm)):
            with Locations((cx, cy)):
                RectangleRounded(cw, ch, min(params.corner_fillet_mm, cw / 4.0, ch / 4.0))
        extrude(amount=total_h)

        # 2. PCB 沉台挖空 (Z: 0 .. +recess_depth + 0.1)
        poly = ShapelyPolygon(dut_ir.outline.points_mm)
        if not poly.is_valid:
            poly = poly.buffer(0)
        recess_poly = poly.buffer(params.pcb_fit_mm, join_style=1)
        recess_pts = [(float(x), float(y)) for x, y in recess_poly.exterior.coords]
        recess_solid = _extrude_polygon_2d(recess_pts, 0.0, recess_depth + 0.1)
        bd.add(recess_solid, mode=Mode.SUBTRACT)

        # 3. 左右对称 U 型手指取放缺口 (Z: -0.5 .. +recess_depth + 0.1)
        nw = params.finger_notch_width_mm
        nd = params.finger_notch_depth_mm
        with BuildSketch(Plane.XY.offset(-0.5)):
            with Locations((d_min_x - nd * 0.3, cy), (d_max_x + nd * 0.3, cy)):
                RectangleRounded(nd * 2.0, nw, min(1.5, nd * 0.4))
        extrude(amount=recess_depth + 0.6, mode=Mode.SUBTRACT)

        # 4. 底面器件让位槽
        for comp in dut_ir.components:
            if comp.side == "bottom" and comp.bbox_mm is not None:
                bx0, by0, bx1, by1 = comp.bbox_mm
                pad_xy = 0.5
                bw = (bx1 - bx0) + 2 * pad_xy
                bh = (by1 - by0) + 2 * pad_xy
                bcx = (bx0 + bx1) / 2.0
                bcy = (by0 + by1) / 2.0
                pocket_z_bot = -(comp.height_mm + 0.5)
                with BuildSketch(Plane.XY.offset(pocket_z_bot)):
                    with Locations((bcx, bcy)):
                        Rectangle(bw, bh)
                extrude(amount=(0.1 - pocket_z_bot), mode=Mode.SUBTRACT)

        # 5. 探针导向通孔 (Z: -tray_base_thickness_mm - 0.5 .. +0.5)
        for pr in probe_plan.probes:
            spec = PROBE_SPECS[pr.probe_type]
            hole_r = (spec.body_dia_mm + params.probe_guide_clearance_mm) / 2.0
            with Locations((pr.dut_x_mm, pr.dut_y_mm, -params.tray_base_thickness_mm - 0.5)):
                Cylinder(
                    radius=hole_r,
                    height=params.tray_base_thickness_mm + 1.0,
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                    mode=Mode.SUBTRACT,
                )

        # 6. 四角 M3 安装定位孔
        for hx, hy in _corner_holes(dut_ir, params.margin_mm):
            with Locations((hx, hy, -params.tray_base_thickness_mm - 0.5)):
                Cylinder(
                    radius=params.mounting_hole_dia_mm / 2.0,
                    height=total_h + 1.0,
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                    mode=Mode.SUBTRACT,
                )

        # 7. 若 DUT 自带安装孔且启用 mounting_holes 策略，生成向上定位销柱
        if probe_plan.alignment_strategy == "mounting_holes":
            for mh in dut_ir.mounting_holes:
                pin_r = max(0.6, (mh.diameter_mm - 0.15) / 2.0)
                with Locations((mh.x_mm, mh.y_mm, 0.0)):
                    Cylinder(
                        radius=pin_r,
                        height=recess_depth + 1.5,
                        align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                        mode=Mode.ADD,
                    )

        # 8. 安全倒角兜底（防止贴边孔导致 OCC 倒角异常）
        try:
            chamfer(tray.edges().filter_by(Axis.Z), length=0.4)
        except Exception:
            pass

    return tray.part


def compute_inner_height_mm(dut_ir: DutIR, params: JigParams) -> float:
    if params.enclosure_inner_height_mm is not None:
        return float(params.enclosure_inner_height_mm)
    top_max_h = max((c.height_mm for c in dut_ir.components if c.side == "top"), default=2.0)
    return max(5.0, round(top_max_h + 1.5, 2))


def build_lid(dut_ir: DutIR, params: JigParams) -> tuple[bd.Part, float, float]:
    """构建顶面避让压板 / 外壳上盖，返回 (Part, inner_height_mm, cavity_ceiling_z_mm)。"""
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = d_min_x - params.margin_mm
    c_min_y = d_min_y - params.margin_mm
    c_max_x = d_max_x + params.margin_mm
    c_max_y = d_max_y + params.margin_mm
    cx = (c_min_x + c_max_x) / 2.0
    cy = (c_min_y + c_max_y) / 2.0
    cw = c_max_x - c_min_x
    ch = c_max_y - c_min_y

    z_base = dut_ir.outline.thickness_mm
    inner_h = compute_inner_height_mm(dut_ir, params)
    z_ceiling = z_base + inner_h
    total_h = inner_h + params.lid_thickness_mm

    dw = (d_max_x - d_min_x) + 2 * params.pcb_fit_mm
    dh = (d_max_y - d_min_y) + 2 * params.pcb_fit_mm
    dcx = (d_min_x + d_max_x) / 2.0
    dcy = (d_min_y + d_max_y) / 2.0

    with BuildPart() as lid:
        # 1. 上盖外轮廓 (Z: z_base .. z_base + total_h)
        with BuildSketch(Plane.XY.offset(z_base)):
            with Locations((cx, cy)):
                RectangleRounded(cw, ch, min(params.corner_fillet_mm, cw / 4.0, ch / 4.0))
        extrude(amount=total_h)

        # 2. 内部器件避让空腔 (Z: z_base - 0.1 .. z_ceiling)
        with BuildSketch(Plane.XY.offset(z_base - 0.1)):
            with Locations((dcx, dcy)):
                RectangleRounded(dw, dh, 1.5)
        extrude(amount=inner_h + 0.1, mode=Mode.SUBTRACT)

        # 3. 边沿接口侧壁开孔（Type-C / PH2.0 / 拨动开关等）
        for comp in dut_ir.components:
            if comp.side != "top" or comp.bbox_mm is None:
                continue
            if not _EDGE_CONNECTOR_RE.search(f"{comp.footprint} {comp.name}"):
                continue
            bx0, by0, bx1, by1 = comp.bbox_mm
            dists = {
                "left": abs(bx0 - d_min_x),
                "right": abs(d_max_x - bx1),
                "bottom": abs(by0 - d_min_y),
                "top": abs(d_max_y - by1),
            }
            nearest_edge, edge_dist = min(dists.items(), key=lambda kv: kv[1])
            if edge_dist > 5.0:
                continue

            cut_h = min(inner_h - 0.2, comp.height_mm + 0.8) if inner_h > 1.0 else comp.height_mm + 0.8
            cut_h = max(1.0, cut_h)
            if nearest_edge in ("left", "right"):
                wy = (by0 + by1) / 2.0
                wh = (by1 - by0) + 1.6
                wx = (c_min_x + d_min_x) / 2.0 if nearest_edge == "left" else (d_max_x + c_max_x) / 2.0
                ww = params.margin_mm + 2.0
            else:
                wx = (bx0 + bx1) / 2.0
                ww = (bx1 - bx0) + 1.6
                wy = (c_min_y + d_min_y) / 2.0 if nearest_edge == "bottom" else (d_max_y + c_max_y) / 2.0
                wh = params.margin_mm + 2.0

            with BuildSketch(Plane.XY.offset(z_base - 0.1)):
                with Locations((wx, wy)):
                    Rectangle(ww, wh)
            extrude(amount=cut_h + 0.1, mode=Mode.SUBTRACT)

        # 4. 四角 M3 锁紧通孔
        for hx, hy in _corner_holes(dut_ir, params.margin_mm):
            with Locations((hx, hy, z_base - 0.5)):
                Cylinder(
                    radius=params.mounting_hole_dia_mm / 2.0,
                    height=total_h + 1.0,
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                    mode=Mode.SUBTRACT,
                )

    return lid.part, inner_h, round(z_ceiling, 4)


def export_cad_outputs(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    output_dir: str | Path,
    params: JigParams | None = None,
) -> CadBuildResult:
    """生成并导出 STEP / STL / 3MF 3D 夹具与外壳。"""
    p = params or JigParams()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tray_part = build_tray(dut_ir, probe_plan, p)
    lid_part, inner_h, z_ceiling = build_lid(dut_ir, p)
    assembly = Compound(children=[tray_part, lid_part])

    tray_step = out_dir / "tray.step"
    lid_step = out_dir / "lid.step"
    asm_step = out_dir / "assembly.step"
    tray_stl = out_dir / "tray.stl"
    lid_stl = out_dir / "lid.stl"
    tray_3mf = out_dir / "tray.3mf"
    lid_3mf = out_dir / "lid.3mf"

    export_step(tray_part, str(tray_step))
    export_step(lid_part, str(lid_step))
    export_step(assembly, str(asm_step))

    # 显式 STL 网格公差 (参考 NingZiXi/mason 加速策略)
    export_stl(tray_part, str(tray_stl), tolerance=0.01, angular_tolerance=0.1)
    export_stl(lid_part, str(lid_stl), tolerance=0.01, angular_tolerance=0.1)

    trimesh.load_mesh(str(tray_stl)).export(str(tray_3mf), file_type="3mf")
    trimesh.load_mesh(str(lid_stl)).export(str(lid_3mf), file_type="3mf")

    return CadBuildResult(
        tray_step=str(tray_step),
        lid_step=str(lid_step),
        assembly_step=str(asm_step),
        tray_stl=str(tray_stl),
        lid_stl=str(lid_stl),
        tray_3mf=str(tray_3mf),
        lid_3mf=str(lid_3mf),
        inner_height_mm=inner_h,
        cavity_ceiling_z_mm=z_ceiling,
        corner_holes_mm=_corner_holes(dut_ir, p.margin_mm),
    )
