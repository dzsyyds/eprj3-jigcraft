"""v0.9.0 多板叠层装配（Multi-Board Stackup）运动学对齐、板间防撞检测与水密外壳生成引擎。

MVP 支持 3 种主流多板形态：
1. 同轴平行叠层（Sandwich）：公共安装孔自动对齐 + 双通六角铜柱选型与 BOM；
2. 错位阶梯 / 局部子板（Mezzanine）：中心偏移对齐 + 下壳阶梯定位台肩/柱；
3. 上下盖分装（Clamshell）：底壳锁主板 + 上盖倒扣锁屏/灯/按键板。
"""

from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any, Literal

import manifold3d
import numpy as np
import trimesh
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field
from shapely.geometry import Polygon as ShapelyPolygon, box as sbox
from shapely.geometry.polygon import orient as orient_poly

from jigcraft.cad.interference import (
    ClashRecord,
    MeshQuality,
    _bool_intersection_volume,
    _build_component_mesh,
    _build_dut_pcb_mesh,
    _build_protrusion_mesh,
    board_shapely_polygon,
)
from jigcraft.cad.mold_engine import (
    _compute_wall_pins,
    extract_pcb_features,
    manifold_to_trimesh,
    trimesh_to_manifold,
)
from jigcraft.cad.shell_features import (
    _csv_safe_cell,
    _load_cjk_font,
    render_exploded_view_png,
)
from jigcraft.ir.models import (
    AssemblyIR,
    BoardLayerSpec,
    BoardMateRule,
    BoardPose,
    DutIR,
    InterBoardClash,
    LayerGapSummary,
    MatchedHolePair,
    StackupCheckReport,
    StandoffSpec,
)

STANDARD_STANDOFF_LENGTHS_MM: tuple[float, ...] = (
    3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 18.0, 20.0, 25.0, 30.0
)

INTERCONNECT_HEIGHT_PRESETS_MM: dict[str, float] = {
    "pin_header_254_11mm": 11.0,
    "smd_female_254_8p5mm": 8.5,
    "b2b_low_profile_5mm": 5.0,
}

BOARD_LAYER_COLORS: tuple[tuple[int, int, int], ...] = (
    (16, 185, 129),   # Emerald — Board 0 (Main)
    (59, 130, 246),   # Blue — Board 1
    (245, 158, 11),   # Amber — Board 2
    (139, 92, 246),   # Violet — Board 3
    (236, 72, 153),   # Pink — Board 4
)


class MultiBoardShellParams(BaseModel):
    """多板叠层外壳生成参数。"""

    style: Literal["box_rounded", "handheld", "puck", "robot"] = "box_rounded"
    wall_thickness_mm: float = Field(default=2.2, ge=1.2, le=8.0)
    clearance_mm: float = Field(default=0.8, ge=0.2, le=10.0)
    pcb_fit_mm: float = Field(default=0.25, ge=0.05, le=2.0)
    fastener_type: Literal["pin", "m2_insert", "m3_screw"] = "m2_insert"
    led_windows: bool = True
    semantic_cutouts: bool = True
    vent_grille_pro: bool = False
    vent_pattern: Literal["louver", "hex"] = "louver"
    top_engrave_text: str = ""
    oring_seal_groove: bool = False
    safety_margin_mm: float = Field(default=1.0, ge=0.2, le=10.0)
    auto_fix_standoff: bool = False
    render_static_pngs: bool = True
    print_profile: Literal["custom", "fdm_04", "jlc_sla", "sls_nylon"] = "custom"


class MultiBoardShellResult(BaseModel):
    """多板叠层外壳与检测报告总输出。"""

    ok: bool
    assembly_name: str
    style: str
    board_count: int
    outer_extents_mm: tuple[float, float, float]
    parting_z_mm: float
    stackup_report: StackupCheckReport
    bottom_shell_stl: str
    top_shell_stl: str
    assembly_stl: str
    bottom_shell_3mf: str
    top_shell_3mf: str
    board_stl_paths: dict[str, str] = Field(default_factory=dict)
    board_glb_paths: dict[str, str] = Field(default_factory=dict)
    board_real_3d_flags: dict[str, bool] = Field(default_factory=dict)
    preview_png: str | None = None
    exploded_view_png: str | None = None
    mechanical_bom_md: str
    mechanical_bom_csv: str
    mechanical_bom_rows: list[dict[str, Any]] = Field(default_factory=list)
    total_interference_volume_mm3: float
    clashes: list[ClashRecord] = Field(default_factory=list)
    mesh_qualities: list[MeshQuality] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    print_plate_3mf: str | None = None
    print_profile_meta: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 1. Pose Transform & Geometry Helpers
# ---------------------------------------------------------------------------


def _recommend_commercial_standoff(min_safe_mm: float) -> float:
    for std_len in STANDARD_STANDOFF_LENGTHS_MM:
        if std_len + 1e-6 >= min_safe_mm:
            return std_len
    return float(math.ceil(min_safe_mm))


def _infer_thread(diameter_mm: float) -> Literal["M2", "M2.5", "M3"]:
    if diameter_mm <= 2.45:
        return "M2"
    if diameter_mm <= 2.95:
        return "M2.5"
    return "M3"


def _board_center_xy(dut: DutIR) -> tuple[float, float]:
    bx0, by0, bx1, by1 = dut.outline.bbox_mm
    return (bx0 + bx1) * 0.5, (by0 + by1) * 0.5


def _transform_point_2d(
    x: float,
    y: float,
    cx: float,
    cy: float,
    pose: BoardPose,
) -> tuple[float, float]:
    lx = x - cx
    ly = y - cy
    if pose.flip_180:
        ly = -ly
    rad = math.radians(pose.rot_z_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    rx = lx * ca - ly * sa
    ry = lx * sa + ly * ca
    return (cx + pose.dx_mm + rx, cy + pose.dy_mm + ry)


def _orient_ring(pts: list[tuple[float, float]], ccw: bool = True) -> list[tuple[float, float]]:
    if len(pts) < 3:
        return list(pts)
    p = ShapelyPolygon(pts)
    if not p.is_valid:
        p = p.buffer(0)
        if hasattr(p, "geoms"):
            p = max(p.geoms, key=lambda g: g.area)
    if p.is_empty:
        return list(pts)
    op = orient_poly(p, sign=1.0 if ccw else -1.0)
    coords = [(round(float(x), 4), round(float(y), 4)) for x, y in op.exterior.coords]
    if len(coords) > 1 and coords[0] == coords[-1]:
        coords = coords[:-1]
    return coords


def transform_dut_ir(dut: DutIR, pose: BoardPose) -> DutIR:
    """将 DutIR 的 XY 几何实体按 pose（不含 Z 平移）变换到装配全局坐标系。"""
    cx, cy = _board_center_xy(dut)
    new_pts = [_transform_point_2d(x, y, cx, cy, pose) for x, y in dut.outline.points_mm]
    new_pts = _orient_ring(new_pts, ccw=True)
    new_cutouts = [
        _orient_ring([_transform_point_2d(x, y, cx, cy, pose) for x, y in hole], ccw=False)
        for hole in (dut.outline.cutouts_mm or [])
        if len(hole) >= 3
    ]

    xs = [p[0] for p in new_pts]
    ys = [p[1] for p in new_pts]
    bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)

    new_outline = dut.outline.model_copy(
        update={
            "points_mm": new_pts,
            "cutouts_mm": new_cutouts,
            "bbox_mm": (round(bx0, 4), round(by0, 4), round(bx1, 4), round(by1, 4)),
            "width_mm": round(bx1 - bx0, 4),
            "height_mm": round(by1 - by0, 4),
        }
    )

    new_holes = []
    for mh in dut.mounting_holes:
        nx, ny = _transform_point_2d(mh.x_mm, mh.y_mm, cx, cy, pose)
        new_holes.append(mh.model_copy(update={"x_mm": round(nx, 4), "y_mm": round(ny, 4)}))

    new_pads = []
    for pad in dut.pads:
        nx, ny = _transform_point_2d(pad.x_mm, pad.y_mm, cx, cy, pose)
        new_side = pad.side
        if pose.flip_180 and pad.side in ("top", "bottom"):
            new_side = "bottom" if pad.side == "top" else "top"
        new_rot = ((-pad.rotation_deg) if pose.flip_180 else pad.rotation_deg) + pose.rot_z_deg
        new_pads.append(
            pad.model_copy(
                update={
                    "x_mm": round(nx, 4),
                    "y_mm": round(ny, 4),
                    "side": new_side,
                    "rotation_deg": round(new_rot % 360.0, 3),
                }
            )
        )

    new_vias = []
    for via in dut.vias:
        nx, ny = _transform_point_2d(via.x_mm, via.y_mm, cx, cy, pose)
        new_vias.append(via.model_copy(update={"x_mm": round(nx, 4), "y_mm": round(ny, 4)}))

    new_comps = []
    for comp in dut.components:
        nx, ny = _transform_point_2d(comp.x_mm, comp.y_mm, cx, cy, pose)
        new_side = comp.side
        if pose.flip_180:
            new_side = "bottom" if comp.side == "top" else "top"
        new_rot = ((-comp.rotation_deg) if pose.flip_180 else comp.rotation_deg) + pose.rot_z_deg
        new_bbox = None
        if comp.bbox_mm is not None:
            cbx0, cby0, cbx1, cby1 = comp.bbox_mm
            corners = [
                _transform_point_2d(cbx0, cby0, cx, cy, pose),
                _transform_point_2d(cbx1, cby0, cx, cy, pose),
                _transform_point_2d(cbx1, cby1, cx, cy, pose),
                _transform_point_2d(cbx0, cby1, cx, cy, pose),
            ]
            new_bbox = (
                round(min(p[0] for p in corners), 4),
                round(min(p[1] for p in corners), 4),
                round(max(p[0] for p in corners), 4),
                round(max(p[1] for p in corners), 4),
            )
        new_comps.append(
            comp.model_copy(
                update={
                    "x_mm": round(nx, 4),
                    "y_mm": round(ny, 4),
                    "side": new_side,
                    "rotation_deg": round(new_rot % 360.0, 3),
                    "bbox_mm": new_bbox,
                }
            )
        )

    return dut.model_copy(
        update={
            "outline": new_outline,
            "mounting_holes": new_holes,
            "pads": new_pads,
            "vias": new_vias,
            "components": new_comps,
        }
    )


def build_transformed_board_meshes(
    dut: DutIR,
    pose: BoardPose,
) -> tuple[trimesh.Trimesh, list[tuple[str, str, trimesh.Trimesh]], DutIR]:
    """构建已变换到全局 XYZ 坐标系的 PCB 本体网格与所有器件网格列表。"""
    t_dut = transform_dut_ir(dut, pose)
    pcb_mesh = _build_dut_pcb_mesh(t_dut)
    pcb_mesh.apply_translation([0.0, 0.0, float(pose.z_offset_mm)])
    pcb_t = float(t_dut.outline.thickness_mm)
    comp_meshes: list[tuple[str, str, trimesh.Trimesh]] = []
    for comp in t_dut.components:
        if comp.bbox_mm is None:
            continue
        des = comp.designator or comp.primitive_id
        if comp.height_mm > 0.05:
            cm = _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm)
            cm.apply_translation([0.0, 0.0, float(pose.z_offset_mm)])
            comp_meshes.append((des, comp.side, cm))
        if comp.through_protrusion_mm > 0.05:
            opp_side = "bottom" if comp.side == "top" else "top"
            pm = _build_protrusion_mesh(comp.bbox_mm, comp.side, pcb_t, comp.through_protrusion_mm)
            pm.apply_translation([0.0, 0.0, float(pose.z_offset_mm)])
            comp_meshes.append((f"{des}[焊脚]", opp_side, pm))
    return pcb_mesh, comp_meshes, t_dut


# ---------------------------------------------------------------------------
# 2. Kinematics / Hole-Alignment Solver
# ---------------------------------------------------------------------------


def _solve_kabsch_2d(
    src_pts: np.ndarray,
    dst_pts: np.ndarray,
) -> tuple[float, float, float, float]:
    """返回 (rot_z_deg, tx, ty, rms_err)，使 R * src + t ≈ dst。"""
    src_mean = src_pts.mean(axis=0)
    dst_mean = dst_pts.mean(axis=0)
    sc = src_pts - src_mean
    dc = dst_pts - dst_mean
    h_mat = sc.T @ dc
    u, _, vt = np.linalg.svd(h_mat)
    r_mat = vt.T @ u.T
    if np.linalg.det(r_mat) < 0:
        vt[-1, :] *= -1
        r_mat = vt.T @ u.T
    rot_deg = math.degrees(math.atan2(r_mat[1, 0], r_mat[0, 0]))
    t_vec = dst_mean - (r_mat @ src_mean)
    transformed = (src_pts @ r_mat.T) + t_vec
    rms = float(np.sqrt(np.mean(np.sum((transformed - dst_pts) ** 2, axis=1))))
    return rot_deg, float(t_vec[0]), float(t_vec[1]), rms


def _local_hole_pts(dut: DutIR, flip_180: bool) -> list[tuple[str, float, float, float]]:
    cx, cy = _board_center_xy(dut)
    out: list[tuple[str, float, float, float]] = []
    for mh in dut.mounting_holes:
        lx = mh.x_mm - cx
        ly = -(mh.y_mm - cy) if flip_180 else (mh.y_mm - cy)
        out.append((mh.id, lx, ly, float(mh.diameter_mm)))
    return out


def _auto_match_holes(
    ref_dut: DutIR,
    cur_dut: DutIR,
    *,
    flip_180: bool,
    preferred_rot_deg: float = 0.0,
    tol_mm: float = 0.85,
) -> tuple[float, float, float, list[MatchedHolePair], float] | None:
    """在参考板与当前板安装孔之间自动搜索最佳刚体旋转+平移配对。

    返回 (dx_mm, dy_mm, rot_z_deg, matched_pairs, rms_err) 或 None。
    """
    ref_holes = [(mh.id, float(mh.x_mm), float(mh.y_mm), float(mh.diameter_mm)) for mh in ref_dut.mounting_holes]
    cur_local = _local_hole_pts(cur_dut, flip_180=flip_180)
    if len(ref_holes) < 2 or len(cur_local) < 2:
        return None

    cx_cur, cy_cur = _board_center_xy(cur_dut)
    candidate_angles: set[float] = {0.0, 90.0, 180.0, 270.0, preferred_rot_deg % 360.0}
    for i in range(len(ref_holes)):
        for j in range(i + 1, len(ref_holes)):
            rvx = ref_holes[j][1] - ref_holes[i][1]
            rvy = ref_holes[j][2] - ref_holes[i][2]
            rlen = math.hypot(rvx, rvy)
            if rlen < 2.0:
                continue
            rang = math.degrees(math.atan2(rvy, rvx))
            for a in range(len(cur_local)):
                for b in range(a + 1, len(cur_local)):
                    cvx = cur_local[b][1] - cur_local[a][1]
                    cvy = cur_local[b][2] - cur_local[a][2]
                    clen = math.hypot(cvx, cvy)
                    if abs(clen - rlen) > tol_mm:
                        continue
                    cang = math.degrees(math.atan2(cvy, cvx))
                    candidate_angles.add(round((rang - cang) % 360.0, 3))
                    candidate_angles.add(round((rang - cang + 180.0) % 360.0, 3))

    best_score: tuple[int, float, float] | None = None
    best_result: tuple[float, float, float, list[MatchedHolePair], float] | None = None

    for ang in sorted(candidate_angles):
        rad = math.radians(ang)
        ca, sa = math.cos(rad), math.sin(rad)
        cur_rot = [(hid, lx * ca - ly * sa, lx * sa + ly * ca, dia) for hid, lx, ly, dia in cur_local]
        # 枚举锚点对 (ref_hole[i] <-> cur_hole[a]) 生成平移
        for ri, (_, rx, ry, _) in enumerate(ref_holes):
            for ai, (_, ax, ay, _) in enumerate(cur_rot):
                tx = rx - ax
                ty = ry - ay
                used_ref: set[int] = set()
                matches: list[tuple[int, int, float]] = []
                for ci, (_, qx, qy, _) in enumerate(cur_rot):
                    px, py = qx + tx, qy + ty
                    best_rj = -1
                    best_d = tol_mm + 1e-6
                    for rj, (_, rjx, rjy, _) in enumerate(ref_holes):
                        if rj in used_ref:
                            continue
                        d = math.hypot(px - rjx, py - rjy)
                        if d < best_d:
                            best_d = d
                            best_rj = rj
                    if best_rj >= 0:
                        used_ref.add(best_rj)
                        matches.append((best_rj, ci, best_d))
                if len(matches) < 2:
                    continue
                rms = math.sqrt(sum(m[2] ** 2 for m in matches) / len(matches))
                ang_diff = abs(((ang - preferred_rot_deg + 180.0) % 360.0) - 180.0)
                score = (len(matches), -round(rms, 4), -round(ang_diff, 3))
                if best_score is None or score > best_score:
                    best_score = score
                    pairs = [
                        MatchedHolePair(
                            lower_board_id="",
                            upper_board_id="",
                            lower_hole_id=ref_holes[rj][0],
                            upper_hole_id=cur_local[ci][0],
                            x_mm=round(ref_holes[rj][1], 4),
                            y_mm=round(ref_holes[rj][2], 4),
                            diameter_mm=round(min(ref_holes[rj][3], cur_local[ci][3]), 3),
                        )
                        for rj, ci, _ in matches
                    ]
                    dx_mm = tx - cx_cur
                    dy_mm = ty - cy_cur
                    best_result = (round(dx_mm, 4), round(dy_mm, 4), round(ang % 360.0, 3), pairs, rms)

    return best_result


def _fallback_support_points(t_dut: DutIR) -> list[tuple[float, float, float]]:
    """当子板无匹配孔时，返回自身安装孔坐标或 4 角内缩点 (x, y, dia)。"""
    if len(t_dut.mounting_holes) >= 2:
        return [(float(mh.x_mm), float(mh.y_mm), float(mh.diameter_mm)) for mh in t_dut.mounting_holes]
    bx0, by0, bx1, by1 = t_dut.outline.bbox_mm
    ins = min(3.5, max(1.8, min(bx1 - bx0, by1 - by0) * 0.14))
    return [
        (bx0 + ins, by0 + ins, 2.5),
        (bx1 - ins, by0 + ins, 2.5),
        (bx1 - ins, by1 - ins, 2.5),
        (bx0 + ins, by1 - ins, 2.5),
    ]


def solve_assembly_poses(
    assembly: AssemblyIR,
) -> tuple[
    dict[str, BoardPose],
    dict[str, DutIR],
    list[MatchedHolePair],
    list[StandoffSpec],
    dict[str, str],
    list[str],
]:
    """求解装配体中每块板的全局位姿、配对安装孔与铜柱/支撑柱列表。"""
    poses: dict[str, BoardPose] = {}
    transformed_duts: dict[str, DutIR] = {}
    matched_holes: list[MatchedHolePair] = []
    standoffs: list[StandoffSpec] = []
    align_modes: dict[str, str] = {}
    warnings: list[str] = list(assembly.warnings)

    for idx, board in enumerate(assembly.boards):
        bid = board.board_id
        if idx == 0:
            pose = board.pose.model_copy() if board.pose is not None else BoardPose()
            poses[bid] = pose
            transformed_duts[bid] = transform_dut_ir(board.dut, pose)
            align_modes[bid] = "anchor"
            continue

        if board.pose is not None and board.mate is None:
            pose = board.pose.model_copy()
            poses[bid] = pose
            transformed_duts[bid] = transform_dut_ir(board.dut, pose)
            align_modes[bid] = "explicit_pose"
            continue

        mate = board.mate or BoardMateRule()
        ref_id = mate.ref_board_id if (mate.ref_board_id and mate.ref_board_id in poses) else assembly.boards[idx - 1].board_id
        ref_pose = poses[ref_id]
        ref_t_dut = transformed_duts[ref_id]
        z_offset = round(ref_pose.z_offset_mm + float(ref_t_dut.outline.thickness_mm) + float(mate.standoff_mm), 4)

        cur_cx, cur_cy = _board_center_xy(board.dut)
        ref_cx, ref_cy = _board_center_xy(ref_t_dut)

        resolved_pose: BoardPose | None = None
        board_pairs: list[MatchedHolePair] = []
        mode_used = "center_offset"

        if mate.kind == "hole_align" and mate.source_hole_ids and mate.target_hole_ids:
            ref_map = {mh.id: mh for mh in ref_t_dut.mounting_holes}
            cur_map = {hid: (lx, ly, dia) for hid, lx, ly, dia in _local_hole_pts(board.dut, mate.flip_180)}
            src_list, dst_list, tmp_pairs = [], [], []
            for shid, thid in zip(mate.source_hole_ids, mate.target_hole_ids):
                if shid in cur_map and thid in ref_map:
                    lx, ly, dia = cur_map[shid]
                    rmh = ref_map[thid]
                    src_list.append([lx, ly])
                    dst_list.append([rmh.x_mm, rmh.y_mm])
                    tmp_pairs.append(
                        MatchedHolePair(
                            lower_board_id=ref_id,
                            upper_board_id=bid,
                            lower_hole_id=thid,
                            upper_hole_id=shid,
                            x_mm=round(rmh.x_mm, 4),
                            y_mm=round(rmh.y_mm, 4),
                            diameter_mm=round(min(dia, rmh.diameter_mm), 3),
                        )
                    )
            if len(src_list) >= 2:
                rot_deg, tx, ty, rms = _solve_kabsch_2d(np.array(src_list), np.array(dst_list))
                if rms <= 1.2:
                    resolved_pose = BoardPose(
                        dx_mm=round(tx - cur_cx + mate.dx_mm, 4),
                        dy_mm=round(ty - cur_cy + mate.dy_mm, 4),
                        z_offset_mm=z_offset,
                        rot_z_deg=round(rot_deg % 360.0, 3),
                        flip_180=mate.flip_180,
                    )
                    board_pairs = tmp_pairs
                    mode_used = "hole_align"
            elif len(src_list) == 1:
                rad = math.radians(mate.rot_z_deg)
                ca, sa = math.cos(rad), math.sin(rad)
                lx, ly = src_list[0]
                rx, ry = lx * ca - ly * sa, lx * sa + ly * ca
                tx, ty = dst_list[0][0] - rx, dst_list[0][1] - ry
                resolved_pose = BoardPose(
                    dx_mm=round(tx - cur_cx + mate.dx_mm, 4),
                    dy_mm=round(ty - cur_cy + mate.dy_mm, 4),
                    z_offset_mm=z_offset,
                    rot_z_deg=round(mate.rot_z_deg % 360.0, 3),
                    flip_180=mate.flip_180,
                )
                board_pairs = tmp_pairs
                mode_used = "hole_align_single"

        elif mate.kind == "auto_hole_match":
            found = _auto_match_holes(
                ref_t_dut,
                board.dut,
                flip_180=mate.flip_180,
                preferred_rot_deg=mate.rot_z_deg,
            )
            if found is not None:
                dx_mm, dy_mm, rot_deg, pairs, _rms = found
                resolved_pose = BoardPose(
                    dx_mm=round(dx_mm + mate.dx_mm, 4),
                    dy_mm=round(dy_mm + mate.dy_mm, 4),
                    z_offset_mm=z_offset,
                    rot_z_deg=rot_deg,
                    flip_180=mate.flip_180,
                )
                board_pairs = [
                    p.model_copy(update={"lower_board_id": ref_id, "upper_board_id": bid})
                    for p in pairs
                ]
                mode_used = "auto_hole_match"
            else:
                warnings.append(
                    f"板卡 '{bid}' 与参考板 '{ref_id}' 未找到 ≥2 个匹配安装孔，已自动回退为「中心偏移对齐」"
                )

        if resolved_pose is None:
            resolved_pose = BoardPose(
                dx_mm=round((ref_cx - cur_cx) + mate.dx_mm, 4),
                dy_mm=round((ref_cy - cur_cy) + mate.dy_mm, 4),
                z_offset_mm=z_offset,
                rot_z_deg=round(mate.rot_z_deg % 360.0, 3),
                flip_180=mate.flip_180,
            )
            mode_used = "center_offset"

        poses[bid] = resolved_pose
        t_dut = transform_dut_ir(board.dut, resolved_pose)
        transformed_duts[bid] = t_dut
        align_modes[bid] = mode_used

        if board_pairs and abs(mate.dx_mm) < 1e-3 and abs(mate.dy_mm) < 1e-3 and board.mount_target != "top_shell":
            matched_holes.extend(board_pairs)
            for p in board_pairs:
                thread = _infer_thread(p.diameter_mm)
                standoffs.append(
                    StandoffSpec(
                        kind="coaxial_brass_standoff",
                        lower_board_id=ref_id,
                        upper_board_id=bid,
                        x_mm=p.x_mm,
                        y_mm=p.y_mm,
                        z_bot_mm=round(ref_pose.z_offset_mm + float(ref_t_dut.outline.thickness_mm), 4),
                        z_top_mm=z_offset,
                        length_mm=round(float(mate.standoff_mm), 2),
                        thread=thread,
                        outer_dia_mm=5.0 if thread == "M3" else (4.5 if thread == "M2.5" else 3.8),
                    )
                )
        else:
            # 错位子板 -> 阶梯底柱；上盖分装板 -> 上盖倒扣压柱
            boss_kind: Literal["stepped_floor_boss", "top_lid_boss"] = (
                "top_lid_boss" if board.mount_target == "top_shell" else "stepped_floor_boss"
            )
            for hx, hy, hdia in _fallback_support_points(t_dut):
                thread = _infer_thread(hdia)
                standoffs.append(
                    StandoffSpec(
                        kind=boss_kind,
                        lower_board_id=None if boss_kind == "top_lid_boss" else ref_id,
                        upper_board_id=bid,
                        x_mm=round(hx, 4),
                        y_mm=round(hy, 4),
                        z_bot_mm=0.0 if boss_kind == "stepped_floor_boss" else round(z_offset + float(t_dut.outline.thickness_mm), 4),
                        z_top_mm=z_offset if boss_kind == "stepped_floor_boss" else round(z_offset + float(t_dut.outline.thickness_mm) + 4.0, 4),
                        length_mm=round(z_offset if boss_kind == "stepped_floor_boss" else 4.0, 2),
                        thread=thread,
                        outer_dia_mm=5.4 if thread == "M3" else 4.8,
                    )
                )

    return poses, transformed_duts, matched_holes, standoffs, align_modes, warnings


# ---------------------------------------------------------------------------
# 3. Inter-Board Clearance & Clash Checker
# ---------------------------------------------------------------------------


def check_stackup_clearance(
    assembly: AssemblyIR,
    *,
    safety_margin_mm: float = 1.0,
) -> StackupCheckReport:
    """检查多层板之间所有 XY 重叠器件与板体的净空与 3D 布尔干涉，并推荐最小安全铜柱。"""
    poses, t_duts, matched_holes, standoffs, align_modes, warnings = solve_assembly_poses(assembly)

    board_meshes: dict[str, tuple[trimesh.Trimesh, list[tuple[str, str, trimesh.Trimesh]]]] = {}
    all_min = [math.inf, math.inf, math.inf]
    all_max = [-math.inf, -math.inf, -math.inf]
    for b in assembly.boards:
        bid = b.board_id
        pcb_m, comp_ms, _ = build_transformed_board_meshes(b.dut, poses[bid])
        board_meshes[bid] = (pcb_m, comp_ms)
        for m in [pcb_m] + [cm for _, _, cm in comp_ms]:
            b0, b1 = m.bounds
            for k in range(3):
                all_min[k] = min(all_min[k], float(b0[k]))
                all_max[k] = max(all_max[k], float(b1[k]))

    ordered = sorted(assembly.boards, key=lambda b: poses[b.board_id].z_offset_mm)
    clashes: list[InterBoardClash] = []
    layer_gaps: list[LayerGapSummary] = []

    for i in range(len(ordered) - 1):
        lo = ordered[i]
        hi = ordered[i + 1]
        lo_id, hi_id = lo.board_id, hi.board_id
        lo_pose, hi_pose = poses[lo_id], poses[hi_id]
        lo_dut, hi_dut = t_duts[lo_id], t_duts[hi_id]

        lo_top_z = lo_pose.z_offset_mm + float(lo_dut.outline.thickness_mm)
        hi_bot_z = hi_pose.z_offset_mm
        cur_gap = round(hi_bot_z - lo_top_z, 4)

        lo_poly = board_shapely_polygon(lo_dut).buffer(0.2)
        hi_poly = board_shapely_polygon(hi_dut).buffer(0.2)
        xy_overlap = lo_poly.intersects(hi_poly)

        min_clearance = cur_gap
        max_needed_gap = 0.0
        lo_pcb_m, lo_comps = board_meshes[lo_id]
        hi_pcb_m, hi_comps = board_meshes[hi_id]

        # 收集面向本层间隙的障碍物（含通孔件穿透到对侧的焊脚/定位脚）
        lo_up: list[tuple[str, float, tuple[float, float, float, float], str]] = []
        for c in lo_dut.components:
            if c.bbox_mm is None:
                continue
            des = c.designator or c.primitive_id
            if c.side == "top" and c.height_mm > 0.05:
                lo_up.append((des, float(c.height_mm), c.bbox_mm, des))
            elif c.side == "bottom" and c.through_protrusion_mm > 0.05:
                lo_up.append((f"{des}(穿板焊脚)", float(c.through_protrusion_mm), c.bbox_mm, f"{des}[焊脚]"))

        hi_down: list[tuple[str, float, tuple[float, float, float, float], str]] = []
        for c in hi_dut.components:
            if c.bbox_mm is None:
                continue
            des = c.designator or c.primitive_id
            if c.side == "bottom" and c.height_mm > 0.05:
                hi_down.append((des, float(c.height_mm), c.bbox_mm, des))
            elif c.side == "top" and c.through_protrusion_mm > 0.05:
                hi_down.append((f"{des}(背面焊脚)", float(c.through_protrusion_mm), c.bbox_mm, f"{des}[焊脚]"))

        bn_lo_label = ""
        bn_lo_h = 0.0
        bn_hi_label = ""
        bn_hi_h = 0.0

        mate_hi = hi.mate
        insul_margin = float(safety_margin_mm)
        tol_margin = float(mate_hi.tolerance_margin_mm) if mate_hi is not None else 0.3
        total_margin = insul_margin + tol_margin

        if xy_overlap:
            # 1) 下板朝上障碍（顶面本体 / 底面穿板焊脚） vs 上板底面 (PCB)
            for l_label, l_h, l_bbox, l_mesh_key in lo_up:
                cbox = sbox(*l_bbox)
                if not cbox.intersects(hi_poly):
                    continue
                clr = cur_gap - l_h
                min_clearance = min(min_clearance, clr)
                if l_h > max_needed_gap:
                    max_needed_gap = l_h
                    bn_lo_label, bn_lo_h, bn_hi_label, bn_hi_h = l_label, l_h, "PCB_BOTTOM", 0.0
                if clr < 0.0:
                    cm = next((m for des, side, m in lo_comps if des == l_mesh_key and side == "top"), None)
                    vol = _bool_intersection_volume(cm, hi_pcb_m) if cm is not None else 0.0
                    req = round(l_h + total_margin, 2)
                    clashes.append(
                        InterBoardClash(
                            lower_board_id=lo_id,
                            upper_board_id=hi_id,
                            lower_designator=l_label,
                            upper_designator="PCB_BOTTOM",
                            overlap_volume_mm3=round(max(vol, 0.0), 3),
                            clearance_mm=round(clr, 3),
                            required_standoff_mm=req,
                            suggestion=f"下板 {l_label} (高 {l_h:.1f}mm) 顶到上板 {hi_id} 底面，建议铜柱 ≥ {req:.1f}mm",
                        )
                    )

            # 2) 上板朝下障碍（底面本体 / 顶面通孔背面焊脚） vs 下板顶面 (PCB)
            for h_label, h_h, h_bbox, h_mesh_key in hi_down:
                cbox = sbox(*h_bbox)
                if not cbox.intersects(lo_poly):
                    continue
                clr = cur_gap - h_h
                min_clearance = min(min_clearance, clr)
                if h_h > max_needed_gap:
                    max_needed_gap = h_h
                    bn_lo_label, bn_lo_h, bn_hi_label, bn_hi_h = "PCB_TOP", 0.0, h_label, h_h
                if clr < 0.0:
                    cm = next((m for des, side, m in hi_comps if des == h_mesh_key and side == "bottom"), None)
                    vol = _bool_intersection_volume(cm, lo_pcb_m) if cm is not None else 0.0
                    req = round(h_h + total_margin, 2)
                    clashes.append(
                        InterBoardClash(
                            lower_board_id=lo_id,
                            upper_board_id=hi_id,
                            lower_designator="PCB_TOP",
                            upper_designator=h_label,
                            overlap_volume_mm3=round(max(vol, 0.0), 3),
                            clearance_mm=round(clr, 3),
                            required_standoff_mm=req,
                            suggestion=f"上板 {h_label} (突出 {h_h:.1f}mm) 顶到下板 {lo_id} 顶面，建议铜柱 ≥ {req:.1f}mm",
                        )
                    )

            # 3) 下板朝上障碍 vs 上板朝下障碍（XY 交叠对）
            for l_label, l_h, l_bbox, l_mesh_key in lo_up:
                lbox = sbox(*l_bbox)
                for h_label, h_h, h_bbox, h_mesh_key in hi_down:
                    hbox = sbox(*h_bbox)
                    if not lbox.intersects(hbox):
                        continue
                    combined = l_h + h_h
                    clr = cur_gap - combined
                    min_clearance = min(min_clearance, clr)
                    if combined > max_needed_gap:
                        max_needed_gap = combined
                        bn_lo_label, bn_lo_h, bn_hi_label, bn_hi_h = l_label, l_h, h_label, h_h
                    if clr < 0.0:
                        lcm = next((m for des, side, m in lo_comps if des == l_mesh_key and side == "top"), None)
                        hcm = next((m for des, side, m in hi_comps if des == h_mesh_key and side == "bottom"), None)
                        vol = _bool_intersection_volume(lcm, hcm) if (lcm is not None and hcm is not None) else 0.0
                        req = round(combined + total_margin, 2)
                        clashes.append(
                            InterBoardClash(
                                lower_board_id=lo_id,
                                upper_board_id=hi_id,
                                lower_designator=l_label,
                                upper_designator=h_label,
                                overlap_volume_mm3=round(max(vol, 0.0), 3),
                                clearance_mm=round(clr, 3),
                                required_standoff_mm=req,
                                suggestion=f"下板 {l_label}({l_h:.1f}mm) 与上板 {h_label}({h_h:.1f}mm) 对顶干涉，建议铜柱 ≥ {req:.1f}mm",
                            )
                        )
        else:
            warnings.append(f"'{lo_id}' 与 '{hi_id}' 在 XY 投影上无重叠区域")

        min_safe = round(max(2.0, max_needed_gap + total_margin), 2)
        rec_std = _recommend_commercial_standoff(min_safe)

        # 板间互联连接器定高约束校核（如 2.54 排针+排母 = 11mm）
        ic_kind = mate_hi.interconnect_kind if mate_hi is not None else "none"
        ic_target: float | None = None
        if ic_kind == "custom" and mate_hi is not None and mate_hi.interconnect_height_mm is not None:
            ic_target = round(float(mate_hi.interconnect_height_mm), 2)
        elif ic_kind in INTERCONNECT_HEIGHT_PRESETS_MM:
            ic_target = INTERCONNECT_HEIGHT_PRESETS_MM[ic_kind]
        ic_compatible = True
        if ic_target is not None:
            if ic_target + 1e-6 < min_safe:
                ic_compatible = False
                msg = (
                    f"板间互联定高 {ic_target:.1f}mm 不足：重叠区需 ≥ {min_safe:.1f}mm"
                    + (f"（瓶颈 {bn_lo_label} {bn_lo_h:.1f}mm + {bn_hi_label} {bn_hi_h:.1f}mm）" if (bn_lo_label or bn_hi_label) else "")
                    + "，请改用加高排母或挪开重叠高件"
                )
                warnings.append(msg)
                clashes.append(
                    InterBoardClash(
                        lower_board_id=lo_id,
                        upper_board_id=hi_id,
                        lower_designator=bn_lo_label or "PCB_TOP",
                        upper_designator=bn_hi_label or "PCB_BOTTOM",
                        overlap_volume_mm3=0.0,
                        clearance_mm=round(ic_target - min_safe, 3),
                        required_standoff_mm=min_safe,
                        suggestion=msg,
                    )
                )
            else:
                if abs(cur_gap - ic_target) > 0.35:
                    warnings.append(
                        f"'{lo_id}'→'{hi_id}' 当前铜柱 {cur_gap:.1f}mm 与选定互联件合高 {ic_target:.1f}mm 不匹配，已锁定推荐值为 {ic_target:.1f}mm"
                    )
                rec_std = ic_target

        if bn_lo_label or bn_hi_label:
            parts: list[str] = []
            if bn_lo_label and bn_lo_label != "PCB_TOP":
                parts.append(f"下板 {bn_lo_label} {bn_lo_h:.1f}mm")
            if bn_hi_label and bn_hi_label != "PCB_BOTTOM":
                parts.append(f"上板 {bn_hi_label} {bn_hi_h:.1f}mm")
            bn_desc = " + ".join(parts) if parts else "无高器件重叠"
            bottleneck_summary = (
                f"瓶颈: {bn_desc} + 绝缘 {insul_margin:.1f}mm + 公差 {tol_margin:.1f}mm "
                f"= 最小 {min_safe:.1f}mm → 推荐铜柱 {rec_std:.1f}mm"
            )
            if ic_target is not None:
                bottleneck_summary += f"（{'满足' if ic_compatible else '不满足'}互联定高 {ic_target:.1f}mm）"
        else:
            bottleneck_summary = f"无 XY 重叠高器件干涉 → 推荐铜柱 {rec_std:.1f}mm"

        matched_cnt = sum(1 for p in matched_holes if p.lower_board_id == lo_id and p.upper_board_id == hi_id)
        layer_gaps.append(
            LayerGapSummary(
                lower_board_id=lo_id,
                upper_board_id=hi_id,
                current_standoff_mm=cur_gap,
                min_clearance_mm=round(min_clearance, 3),
                min_safe_standoff_mm=min_safe,
                recommended_commercial_standoff_mm=rec_std,
                matched_hole_count=matched_cnt,
                alignment_mode_used=align_modes.get(hi_id, "center_offset"),
                insulation_margin_mm=round(insul_margin, 2),
                tolerance_margin_mm=round(tol_margin, 2),
                interconnect_kind=ic_kind,
                interconnect_target_mm=ic_target,
                interconnect_compatible=ic_compatible,
                bottleneck_summary=bottleneck_summary,
                tht_protrusion_considered=True,
            )
        )

    bbox_6 = (
        round(all_min[0], 3),
        round(all_min[1], 3),
        round(all_min[2], 3),
        round(all_max[0], 3),
        round(all_max[1], 3),
        round(all_max[2], 3),
    )
    return StackupCheckReport(
        ok=len(clashes) == 0,
        assembly_name=assembly.assembly_name,
        board_count=len(assembly.boards),
        resolved_poses=poses,
        layer_gaps=layer_gaps,
        clashes=clashes,
        matched_holes=matched_holes,
        standoffs=standoffs,
        overall_bbox_mm=bbox_6,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 4. Multi-Board Watertight Enclosure Generator
# ---------------------------------------------------------------------------


def _rounded_rect_manifold(
    cx: float,
    cy: float,
    w: float,
    h: float,
    z0: float,
    z1: float,
    radius: float = 4.0,
    segments: int = 16,
) -> manifold3d.Manifold:
    r = max(0.3, min(radius, min(w, h) * 0.45))
    hx = w * 0.5 - r
    hy = h * 0.5 - r
    pts: list[list[float]] = []
    corners = [(hx, hy, 0.0), (-hx, hy, 90.0), (-hx, -hy, 180.0), (hx, -hy, 270.0)]
    steps = max(4, segments // 4)
    for ox, oy, a0 in corners:
        for s in range(steps + 1):
            ang = math.radians(a0 + 90.0 * s / steps)
            pts.append([cx + ox + r * math.cos(ang), cy + oy + r * math.sin(ang)])
    cs = manifold3d.CrossSection([pts])
    return cs.extrude(max(0.4, z1 - z0)).translate([0.0, 0.0, z0])


def _polygon_to_manifold(poly: ShapelyPolygon, z0: float, z1: float) -> manifold3d.Manifold:
    if not poly.is_valid:
        poly = poly.buffer(0)
    if hasattr(poly, "geoms"):
        poly = max(poly.geoms, key=lambda g: g.area)
    p = orient_poly(poly, sign=1.0)
    ext = [[float(x), float(y)] for x, y in p.exterior.coords[:-1]]
    rings = [ext]
    for interior in p.interiors:
        rings.append([[float(x), float(y)] for x, y in interior.coords[:-1]])
    cs = manifold3d.CrossSection(rings)
    return cs.extrude(max(0.2, z1 - z0)).translate([0.0, 0.0, z0])


def _render_multiboard_preview_png(
    assembly_name: str,
    style: str,
    report: StackupCheckReport,
    bot_mesh: trimesh.Trimesh,
    top_mesh: trimesh.Trimesh,
    board_entries: list[tuple[str, trimesh.Trimesh, tuple[int, int, int]]],
    interference_mm3: float,
    out_path: Path,
) -> str:
    """渲染 2x2 多板工程图：合盖外观 / 叠层剖面(X-Z) / 俯视层叠 / 门禁与铜柱摘要。"""
    w, h = 1280, 820
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    f_title = _load_cjk_font(16)
    f_body = _load_cjk_font(13)
    f_sm = _load_cjk_font(12)

    draw.line([(w // 2, 0), (w // 2, h)], fill=(51, 65, 85), width=2)
    draw.line([(0, h // 2), (w, h // 2)], fill=(51, 65, 85), width=2)

    def _draw_proj(panel_box: tuple[int, int, int, int], title: str, elev: float, azim: float, items: list[tuple[trimesh.Trimesh, tuple[int, int, int], float]]) -> None:
        x0, y0, x1, y1 = panel_box
        draw.text((x0 + 14, y0 + 10), title, fill=(56, 189, 248), font=f_title)
        el = math.radians(elev)
        az = math.radians(azim)
        cam = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
        right = np.cross(np.array([0.0, 0.0, 1.0]), cam)
        if np.linalg.norm(right) < 1e-6:
            right = np.array([1.0, 0.0, 0.0])
        right /= np.linalg.norm(right)
        up = np.cross(cam, right)
        up /= np.linalg.norm(up)

        verts_all = []
        prepped = []
        for mesh, col, dz in items:
            if mesh is None or mesh.is_empty:
                continue
            m = mesh.copy()
            if abs(dz) > 1e-4:
                m.apply_translation([0.0, 0.0, dz])
            v = np.asarray(m.vertices, dtype=float)
            verts_all.append(v)
            prepped.append((m, v, col))
        if not verts_all:
            return
        stacked = np.vstack(verts_all)
        ctr = stacked.mean(axis=0)
        px_a = (stacked - ctr) @ right
        py_a = (stacked - ctr) @ up
        scale = min((x1 - x0 - 44) / max(1e-3, float(px_a.max() - px_a.min())), (y1 - y0 - 60) / max(1e-3, float(py_a.max() - py_a.min())))
        cx_px, cy_px = (x0 + x1) * 0.5, (y0 + y1 + 24) * 0.5
        light = np.array([0.45, -0.35, 0.82])
        light /= np.linalg.norm(light)
        tris = []
        for m, v, base in prepped:
            faces = np.asarray(m.faces)
            vr = v - ctr
            px = cx_px + (vr @ right) * scale
            py = cy_px - (vr @ up) * scale
            pz = vr @ cam
            v0, v1, v2 = v[faces[:, 0]], v[faces[:, 1]], v[faces[:, 2]]
            n = np.cross(v1 - v0, v2 - v0)
            nl = np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
            sh = 0.45 + 0.55 * np.abs((n / nl) @ light)
            dp = (pz[faces[:, 0]] + pz[faces[:, 1]] + pz[faces[:, 2]]) / 3.0
            for i in range(len(faces)):
                f = faces[i]
                s = float(sh[i])
                col = (min(255, int(base[0] * s)), min(255, int(base[1] * s)), min(255, int(base[2] * s)))
                tris.append((float(dp[i]), [(float(px[f[0]]), float(py[f[0]])), (float(px[f[1]]), float(py[f[1]])), (float(px[f[2]]), float(py[f[2]]))], col))
        tris.sort(key=lambda t: t[0])
        for _, poly, col in tris:
            draw.polygon(poly, fill=col)

    _draw_proj((0, 0, w // 2, h // 2), f"1. 合盖装配视图 ({style})", 26, -38, [(bot_mesh, (71, 130, 196), 0.0), (top_mesh, (203, 213, 225), 0.0)])
    # Panel 2: Side elevation showing boards stacked inside Z envelope
    _draw_proj((w // 2, 0, w, h // 2), "2. 多板层叠正侧视 (无外壳遮挡)", 4, 0, [(m, c, 0.0) for _, m, c in board_entries])
    # Panel 3: Top-down XY projection of stacked boards
    _draw_proj((0, h // 2, w // 2, h), "3. 俯视投影对齐校验 (XY Overlay)", 86, 0, [(m, c, 0.0) for _, m, c in board_entries])

    # Panel 4: Summary card
    sx0, sy0 = w // 2 + 24, h // 2 + 14
    draw.text((sx0, sy0), "4. 多板叠层门禁与铜柱摘要", fill=(248, 250, 252), font=f_title)
    yy = sy0 + 38
    status_col = (52, 211, 153) if (report.ok and interference_mm3 <= 0.01) else (248, 113, 113)
    draw.text((sx0, yy), f"装配体: {assembly_name} ({report.board_count} 块 PCB)", fill=(226, 232, 240), font=f_body)
    yy += 26
    draw.text((sx0, yy), f"门禁状态: {'PASS' if (report.ok and interference_mm3 <= 0.01) else 'FAIL'}  |  外壳干涉: {interference_mm3:.4f} mm³", fill=status_col, font=f_body)
    yy += 26
    bx0, by0, bz0, bx1, by1, bz1 = report.overall_bbox_mm
    draw.text((sx0, yy), f"板组总包络: {bx1 - bx0:.1f} × {by1 - by0:.1f} × {bz1 - bz0:.1f} mm", fill=(148, 163, 184), font=f_sm)
    yy += 30
    for lg in report.layer_gaps[:4]:
        draw.text(
            (sx0, yy),
            f"• {lg.lower_board_id} → {lg.upper_board_id}: 间距={lg.current_standoff_mm:.1f}mm, 净空={lg.min_clearance_mm:.1f}mm, 推荐铜柱={lg.recommended_commercial_standoff_mm:.0f}mm ({lg.alignment_mode_used})",
            fill=(203, 213, 225),
            font=f_sm,
        )
        yy += 22
    if report.clashes:
        yy += 8
        draw.text((sx0, yy), f"板间冲突 ({len(report.clashes)} 项):", fill=(248, 113, 113), font=f_body)
        yy += 22
        for cl in report.clashes[:4]:
            draw.text((sx0, yy), f"  ! {cl.suggestion[:48]}", fill=(252, 165, 165), font=f_sm)
            yy += 20
    else:
        yy += 8
        draw.text((sx0, yy), f"支撑件统计: {len(report.standoffs)} 根铜柱/定位柱，无板间碰撞", fill=(52, 211, 153), font=f_body)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out_path))
    return str(out_path)


def _write_multiboard_bom(
    assembly_name: str,
    report: StackupCheckReport,
    fastener_type: str,
    bot_mesh: trimesh.Trimesh,
    top_mesh: trimesh.Trimesh,
    out_dir: Path,
    density_g_cm3: float = 1.24,
) -> tuple[str, str, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    for name, mesh in (("下壳体 (Bottom Shell)", bot_mesh), ("上壳体 (Top Shell)", top_mesh)):
        vol_cm3 = round(abs(float(mesh.volume)) / 1000.0, 2)
        rows.append(
            {
                "item": name,
                "category": "3D打印结构件",
                "spec": f"PLA/PETG ({vol_cm3} cm³)",
                "qty": 1,
                "est_mass_g": round(vol_cm3 * density_g_cm3, 1),
                "notes": "建议 0.2mm 层高 / 20% 填充",
            }
        )

    # 双通六角铜柱按规格分组
    coaxial_groups: dict[tuple[str, float], int] = {}
    boss_screw_groups: dict[str, int] = {}
    for st in report.standoffs:
        if st.kind == "coaxial_brass_standoff":
            key = (st.thread, round(st.length_mm, 1))
            coaxial_groups[key] = coaxial_groups.get(key, 0) + 1
        else:
            boss_screw_groups[st.thread] = boss_screw_groups.get(st.thread, 0) + 1

    for (thread, length_mm), qty in sorted(coaxial_groups.items()):
        rows.append(
            {
                "item": f"双通六角铜柱 ({thread})",
                "category": "板间支撑件",
                "spec": f"{thread}×L{length_mm:g}mm 黄铜隔离柱",
                "qty": qty,
                "est_mass_g": round(qty * 0.45 * (length_mm / 8.0), 1),
                "notes": "上下层 PCB 同轴锁紧",
            }
        )

    for thread, qty in sorted(boss_screw_groups.items()):
        rows.append(
            {
                "item": f"子板固定螺钉 ({thread})",
                "category": "紧固件",
                "spec": f"{thread}×6mm 杯头/平头",
                "qty": qty,
                "est_mass_g": round(qty * 0.25, 1),
                "notes": "用于阶梯柱/上盖压柱固定子板",
            }
        )

    if fastener_type == "m2_insert":
        rows.append({"item": "M2 热熔滚花螺母", "category": "紧固件", "spec": "M2×OD3.2×L3.0", "qty": 4, "est_mass_g": 0.8, "notes": "下壳分型面热压"})
        rows.append({"item": "M2 内六角螺丝", "category": "紧固件", "spec": "M2×10mm 304不锈钢", "qty": 4, "est_mass_g": 1.2, "notes": "上下壳合盖锁紧"})
    elif fastener_type == "m3_screw":
        rows.append({"item": "M3 机牙/自攻螺丝", "category": "紧固件", "spec": "M3×12mm", "qty": 4, "est_mass_g": 2.8, "notes": "上下壳合盖锁紧"})

    md_path = out_dir / "mechanical_bom.md"
    csv_path = out_dir / "mechanical_bom.csv"
    md_lines = [
        f"# 多板装配机械结构 BOM — {assembly_name}",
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


def generate_multiboard_enclosure(
    assembly: AssemblyIR,
    output_dir: str | Path,
    params: MultiBoardShellParams | None = None,
    *,
    board_obj3d_map: dict[str, tuple[str | None, str | None]] | None = None,
) -> MultiBoardShellResult:
    """生成支持多板平行叠层/错位子板/上下盖分装的水密外壳、爆炸图与铜柱 BOM。"""
    p = params or MultiBoardShellParams()
    from jigcraft.cad.print_profile import resolve_print_settings
    from jigcraft.cad.threemf_plate import export_print_plate_3mf

    p_settings = resolve_print_settings(
        p.print_profile,
        float(p.wall_thickness_mm),
        float(p.clearance_mm),
        float(p.pcb_fit_mm),
    )
    if p.print_profile != "custom":
        p = p.model_copy(
            update={
                "wall_thickness_mm": float(p_settings["wall_mm"]),
                "clearance_mm": float(p_settings["clearance_mm"]),
                "pcb_fit_mm": float(p_settings["pcb_fit_mm"]),
            }
        )
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 先做一次板间检查；若启用 auto_fix_standoff，则自动放大冲突层铜柱到推荐标准长度
    report = check_stackup_clearance(assembly, safety_margin_mm=p.safety_margin_mm)
    working_assembly = assembly.model_copy(deep=True)
    extra_warnings: list[str] = list(report.warnings)

    if not report.ok and p.auto_fix_standoff:
        bump_map: dict[str, float] = {}
        for lg in report.layer_gaps:
            if lg.min_clearance_mm < 0.0:
                bump_map[lg.upper_board_id] = max(
                    bump_map.get(lg.upper_board_id, 0.0),
                    lg.recommended_commercial_standoff_mm,
                )
        for b in working_assembly.boards:
            if b.board_id in bump_map:
                if b.mate is None:
                    b.mate = BoardMateRule(standoff_mm=bump_map[b.board_id])
                else:
                    b.mate.standoff_mm = max(b.mate.standoff_mm, bump_map[b.board_id])
                extra_warnings.append(f"已自动将板卡 '{b.board_id}' 铜柱高度调整为 {bump_map[b.board_id]:.0f}mm 以消除板间干涉")
        report = check_stackup_clearance(working_assembly, safety_margin_mm=p.safety_margin_mm)

    poses = report.resolved_poses
    t_duts: dict[str, DutIR] = {}
    board_mesh_map: dict[str, tuple[trimesh.Trimesh, list[tuple[str, str, trimesh.Trimesh]]]] = {}
    keepout_parts: list[manifold3d.Manifold] = []
    board_stl_paths: dict[str, str] = {}
    board_glb_paths: dict[str, str] = {}
    board_real_3d_flags: dict[str, bool] = {}
    board_visual_entries: list[tuple[str, trimesh.Trimesh, tuple[int, int, int]]] = []

    from jigcraft.cad.pcb_visual import (
        MULTIBOARD_SOLDER_MASK_RGB,
        build_colored_pcb_glb,
        build_real_pcb_glb_from_obj_payload,
    )

    for idx, b in enumerate(working_assembly.boards):
        bid = b.board_id
        pose = poses[bid]
        pcb_m, comp_ms, t_dut = build_transformed_board_meshes(b.dut, pose)
        t_duts[bid] = t_dut
        board_mesh_map[bid] = (pcb_m, comp_ms)

        # 导出各层独立组合 STL 供兼容性与静态校验使用
        combined_parts = [pcb_m] + [cm for _, _, cm in comp_ms]
        board_combined = trimesh.util.concatenate(combined_parts)
        b_stl = out_dir / f"board_{idx}_{bid}.stl"
        board_combined.export(str(b_stl))
        board_stl_paths[bid] = str(b_stl)

        # 导出彩色 / 真实 3D 器件 GLB 供 Three.js 交互视口渲染
        tint = MULTIBOARD_SOLDER_MASK_RGB[idx % len(MULTIBOARD_SOLDER_MASK_RGB)]
        b_glb = out_dir / f"board_{idx}_{bid}.glb"
        obj_pair = (board_obj3d_map or {}).get(bid)
        glb_out: Path | None = None
        is_real = False
        if obj_pair and (obj_pair[0] or obj_pair[1]):
            glb_out = build_real_pcb_glb_from_obj_payload(
                b.dut,
                b_glb,
                obj_text=obj_pair[0],
                obj_zip_b64=obj_pair[1],
                pose=pose,
                board_color_rgb=tint,
            )
            is_real = glb_out is not None
        if glb_out is None:
            glb_out = build_colored_pcb_glb(
                b.dut,
                b_glb,
                pose=pose,
                board_color_rgb=tint,
            )
        if glb_out is not None and glb_out.exists():
            board_glb_paths[bid] = str(glb_out)
        board_real_3d_flags[bid] = is_real
        board_visual_entries.append((bid, board_combined, BOARD_LAYER_COLORS[idx % len(BOARD_LAYER_COLORS)]))

        # 累加联合避让体 (PCB + 双面器件包络)
        pcb_poly = board_shapely_polygon(t_dut).buffer(p.pcb_fit_mm)
        pcb_t = float(t_dut.outline.thickness_mm)
        z0 = float(pose.z_offset_mm)
        keepout_parts.append(_polygon_to_manifold(pcb_poly, z0 - 0.15, z0 + pcb_t + 0.15))
        for c in t_dut.components:
            if c.bbox_mm is None or c.height_mm <= 0.05:
                continue
            bx0, by0, bx1, by1 = c.bbox_mm
            sx = max(0.4, (bx1 - bx0) + 0.7)
            sy = max(0.4, (by1 - by0) + 0.7)
            sz = max(0.3, float(c.height_mm) + 0.6)
            cx = (bx0 + bx1) * 0.5
            cy = (by0 + by1) * 0.5
            cz0 = (z0 + pcb_t - 0.15) if c.side == "top" else (z0 - float(c.height_mm) - 0.45)
            keepout_parts.append(
                manifold3d.Manifold.cube([sx, sy, sz], center=False).translate([cx - sx * 0.5, cy - sy * 0.5, cz0])
            )

    unified_keepout = manifold3d.Manifold.batch_boolean(keepout_parts, manifold3d.OpType.Add)

    # 计算总外壳外包络
    bx0, by0, bz0, bx1, by1, bz1 = report.overall_bbox_mm
    wall = float(p.wall_thickness_mm)
    clr = float(p.clearance_mm)
    pad_xy = clr + wall + (2.5 if p.style in ("handheld", "robot") else 1.6)
    pad_z_bot = clr + wall + 2.0
    pad_z_top = clr + wall + 2.2

    ox0, ox1 = bx0 - pad_xy, bx1 + pad_xy
    oy0, oy1 = by0 - pad_xy, by1 + pad_xy
    oz0, oz1 = bz0 - pad_z_bot, bz1 + pad_z_top
    ocx, ocy = (ox0 + ox1) * 0.5, (oy0 + oy1) * 0.5
    odx, ody, odz = ox1 - ox0, oy1 - oy0, oz1 - oz0

    corner_r = min(odx, ody) * (0.28 if p.style == "puck" else (0.14 if p.style == "handheld" else 0.08))
    outer_mf = _rounded_rect_manifold(ocx, ocy, odx, ody, oz0, oz1, radius=max(2.5, corner_r), segments=24)
    if p.style == "robot":
        # 轻量双耳装饰，增强风格辨识度
        ear_r = max(2.8, min(5.5, ody * 0.12))
        ear_l = manifold3d.Manifold.cylinder(odz * 0.55, ear_r, ear_r, 16).rotate([90.0, 0.0, 0.0]).translate([ox0 + 1.0, ocy + ear_r * 0.5, oz1 - odz * 0.35])
        ear_r_m = manifold3d.Manifold.cylinder(odz * 0.55, ear_r, ear_r, 16).rotate([90.0, 0.0, 0.0]).translate([ox1 - 1.0, ocy + ear_r * 0.5, oz1 - odz * 0.35])
        outer_mf = outer_mf + ear_l + ear_r_m

    inner_void = _rounded_rect_manifold(
        ocx,
        ocy,
        max(4.0, odx - 2.0 * wall),
        max(4.0, ody - 2.0 * wall),
        oz0 + wall,
        oz1 - wall,
        radius=max(1.5, corner_r - wall * 0.6),
        segments=24,
    )
    shell_mf = outer_mf - inner_void

    # 为底壳主板 & 阶梯子板 & 上盖分装板构建内部支撑柱
    ordered_boards = sorted(working_assembly.boards, key=lambda b: poses[b.board_id].z_offset_mm)
    support_solids: list[manifold3d.Manifold] = []
    support_holes: list[manifold3d.Manifold] = []
    inner_floor_z = oz0 + wall
    inner_ceil_z = oz1 - wall

    anchor = ordered_boards[0]
    anchor_z = float(poses[anchor.board_id].z_offset_mm)
    for hx, hy, hdia in _fallback_support_points(t_duts[anchor.board_id]):
        boss_h = max(0.8, anchor_z - inner_floor_z)
        support_solids.append(manifold3d.Manifold.cylinder(boss_h, 2.7, 2.7, 20).translate([hx, hy, inner_floor_z]))
        hole_r = max(0.8, min(1.5, hdia * 0.42))
        support_holes.append(manifold3d.Manifold.cylinder(boss_h + 0.2, hole_r, hole_r, 16).translate([hx, hy, inner_floor_z + 0.4]))

    for st in report.standoffs:
        if st.kind == "stepped_floor_boss":
            boss_h = max(1.0, st.z_top_mm - inner_floor_z)
            support_solids.append(manifold3d.Manifold.cylinder(boss_h, st.outer_dia_mm * 0.5, st.outer_dia_mm * 0.5, 20).translate([st.x_mm, st.y_mm, inner_floor_z]))
            support_holes.append(manifold3d.Manifold.cylinder(min(6.0, boss_h), 1.1, 1.1, 16).translate([st.x_mm, st.y_mm, st.z_top_mm - min(6.0, boss_h) + 0.05]))
        elif st.kind == "top_lid_boss":
            boss_h = max(1.0, inner_ceil_z - st.z_bot_mm)
            support_solids.append(manifold3d.Manifold.cylinder(boss_h, st.outer_dia_mm * 0.5, st.outer_dia_mm * 0.5, 20).translate([st.x_mm, st.y_mm, st.z_bot_mm]))
            support_holes.append(manifold3d.Manifold.cylinder(min(5.0, boss_h), 1.05, 1.05, 16).translate([st.x_mm, st.y_mm, st.z_bot_mm - 0.05]))

    if support_solids:
        supp_mf = manifold3d.Manifold.batch_boolean(support_solids, manifold3d.OpType.Add) ^ outer_mf
        if support_holes:
            supp_mf = supp_mf - manifold3d.Manifold.batch_boolean(support_holes, manifold3d.OpType.Add)
        shell_mf = shell_mf + supp_mf

    # 按每块板的真实 Z 高度开侧插接口、顶层 LED/屏幕/按键窗
    cutouts: list[manifold3d.Manifold] = []
    tunnel_len = max(odx, ody) + 24.0
    top_board_id = ordered_boards[-1].board_id
    for b in ordered_boards:
        bid = b.board_id
        t_dut = t_duts[bid]
        z_off = float(poses[bid].z_offset_mm)
        feat = extract_pcb_features(t_dut)

        for port in feat.ports:
            px, py = port.center_xy
            nx, ny = port.outward_normal
            ang = math.degrees(math.atan2(ny, nx))
            pz0 = port.z_bot_mm + z_off
            pz1 = port.z_top_mm + z_off
            in_depth = max(2.5, port.setback_mm + 1.5)
            cutouts.append(
                manifold3d.Manifold.cube([tunnel_len, port.width_mm, max(2.6, pz1 - pz0)], center=False)
                .translate([-in_depth, -port.width_mm * 0.5, pz0])
                .rotate([0.0, 0.0, ang])
                .translate([px, py, 0.0])
            )

        is_top_exposed = (bid == top_board_id) or (b.mount_target == "top_shell")
        if is_top_exposed:
            cut_z0 = z_off + float(t_dut.outline.thickness_mm) + 0.3
            cut_h = max(4.0, (oz1 + 6.0) - cut_z0)
            if p.led_windows and feat.leds:
                for led in feat.leds:
                    cutouts.append(manifold3d.Manifold.cylinder(cut_h, led.radius_mm, led.radius_mm, 20).translate([led.x_mm, led.y_mm, cut_z0]))
            if p.semantic_cutouts and feat.semantic_features:
                for sf in feat.semantic_features:
                    if sf.kind == "display":
                        cutouts.append(
                            manifold3d.Manifold.cube([sf.width_mm + 0.8, sf.height_mm + 0.8, cut_h], center=False).translate(
                                [sf.x_mm - (sf.width_mm + 0.8) * 0.5, sf.y_mm - (sf.height_mm + 0.8) * 0.5, cut_z0]
                            )
                        )
                    elif sf.kind == "button":
                        br = max(2.2, min(sf.width_mm, sf.height_mm) * 0.45)
                        cutouts.append(manifold3d.Manifold.cylinder(cut_h, br, br, 20).translate([sf.x_mm, sf.y_mm, cut_z0]))

    if p.vent_grille_pro:
        v_z0 = inner_ceil_z - 0.5
        v_h = wall + 2.0
        for i in (-2, -1, 0, 1, 2):
            cutouts.append(
                manifold3d.Manifold.cube([min(18.0, odx * 0.35), 1.6, v_h], center=False).translate(
                    [ocx - min(18.0, odx * 0.35) * 0.5, ocy + i * 3.4 - 0.8, v_z0]
                )
            )

    if cutouts:
        shell_mf = shell_mf - manifold3d.Manifold.batch_boolean(cutouts, manifold3d.OpType.Add)

    # 选择合理分型面（默认下板顶 + 1.5mm，且位于上下内壁之间）
    anchor_top_z = anchor_z + float(t_duts[anchor.board_id].outline.thickness_mm)
    z_split = max(inner_floor_z + 2.5, min(inner_ceil_z - 2.5, anchor_top_z + 1.5))

    span_xy = max(odx, ody) + 40.0
    span_z = odz + 40.0
    top_half = manifold3d.Manifold.cube([span_xy, span_xy, span_z], center=False).translate([ox0 - 20.0, oy0 - 20.0, z_split])
    bot_half = manifold3d.Manifold.cube([span_xy, span_xy, span_z], center=False).translate([ox0 - 20.0, oy0 - 20.0, z_split - span_z])

    bottom_mf = shell_mf ^ bot_half
    top_mf = shell_mf ^ top_half

    # 添加分型面定位销/螺丝柱
    pins, pin_r = _compute_wall_pins(bottom_mf, top_mf, z_split, max_pins=4)
    if pins:
        if p.fastener_type == "m2_insert":
            bot_b = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(5.5, 2.6, 2.6, 20).translate([px, py, z_split - 5.5]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            top_b = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(4.2, 2.6, 2.6, 20).translate([px, py, z_split]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            bot_h = [manifold3d.Manifold.cylinder(4.5, 1.6, 1.6, 18).translate([px, py, z_split - 4.45]) for px, py in pins]
            top_h = [manifold3d.Manifold.cylinder(odz + 12.0, 1.15, 1.15, 18).translate([px, py, z_split - 0.3]) for px, py in pins]
            bottom_mf = (bottom_mf + bot_b) - manifold3d.Manifold.batch_boolean(bot_h, manifold3d.OpType.Add)
            top_mf = (top_mf + top_b) - manifold3d.Manifold.batch_boolean(top_h, manifold3d.OpType.Add)
        elif p.fastener_type == "m3_screw":
            bot_b = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(6.0, 3.1, 3.1, 20).translate([px, py, z_split - 6.0]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            top_b = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(4.6, 3.1, 3.1, 20).translate([px, py, z_split]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            bot_h = [manifold3d.Manifold.cylinder(5.2, 2.0, 2.0, 18).translate([px, py, z_split - 5.15]) for px, py in pins]
            top_h = [manifold3d.Manifold.cylinder(odz + 12.0, 1.65, 1.65, 18).translate([px, py, z_split - 0.3]) for px, py in pins]
            bottom_mf = (bottom_mf + bot_b) - manifold3d.Manifold.batch_boolean(bot_h, manifold3d.OpType.Add)
            top_mf = (top_mf + top_b) - manifold3d.Manifold.batch_boolean(top_h, manifold3d.OpType.Add)
        else:
            pin_solids = [manifold3d.Manifold.cylinder(2.6, pin_r, pin_r, 16).translate([px, py, z_split - 0.2]) for px, py in pins]
            pin_holes = [manifold3d.Manifold.cylinder(2.9, pin_r + 0.15, pin_r + 0.15, 16).translate([px, py, z_split - 0.1]) for px, py in pins]
            bottom_mf = bottom_mf + manifold3d.Manifold.batch_boolean(pin_solids, manifold3d.OpType.Add)
            top_mf = top_mf - manifold3d.Manifold.batch_boolean(pin_holes, manifold3d.OpType.Add)

    # 最终强制减去全部 PCB + 器件联合避让体，确保上下壳对任意板层均 0 干涉
    bottom_mf = bottom_mf - unified_keepout
    top_mf = top_mf - unified_keepout

    bot_mesh = manifold_to_trimesh(bottom_mf)
    top_mesh = manifold_to_trimesh(top_mf)

    # 真实 3D 布尔干涉校验
    clashes: list[ClashRecord] = []
    total_int_vol = 0.0
    for part_name, smesh in (("bottom_shell", bot_mesh), ("top_shell", top_mesh)):
        for b in ordered_boards:
            bid = b.board_id
            pcb_m, comp_ms = board_mesh_map[bid]
            vol = _bool_intersection_volume(smesh, pcb_m)
            if vol > 0.01:
                total_int_vol += vol
                clashes.append(
                    ClashRecord(
                        part=part_name,
                        target_designator=f"{bid}:PCB",
                        volume_mm3=round(vol, 4),
                        target_top_z_mm=round(float(pcb_m.bounds[1][2]), 2),
                        cavity_ceiling_z_mm=round(inner_ceil_z, 2),
                        min_raise_mm=0.5,
                        suggestion="增大 clearance_mm 或 wall_thickness_mm",
                    )
                )
            for des, _side, cm in comp_ms:
                cvol = _bool_intersection_volume(smesh, cm)
                if cvol > 0.01:
                    total_int_vol += cvol
                    clashes.append(
                        ClashRecord(
                            part=part_name,
                            target_designator=f"{bid}:{des}",
                            volume_mm3=round(cvol, 4),
                            target_top_z_mm=round(float(cm.bounds[1][2]), 2),
                            cavity_ceiling_z_mm=round(inner_ceil_z, 2),
                            min_raise_mm=0.5,
                            suggestion="检查器件高度与外壳内腔余量",
                        )
                    )

    mesh_qualities = [
        MeshQuality(name="bottom_shell", is_watertight=bool(bot_mesh.is_watertight), volume_mm3=round(abs(float(bot_mesh.volume)), 2), triangle_count=len(bot_mesh.faces)),
        MeshQuality(name="top_shell", is_watertight=bool(top_mesh.is_watertight), volume_mm3=round(abs(float(top_mesh.volume)), 2), triangle_count=len(top_mesh.faces)),
    ]

    bot_stl = out_dir / "bottom_shell.stl"
    top_stl = out_dir / "top_shell.stl"
    bot_3mf = out_dir / "bottom_shell.3mf"
    top_3mf = out_dir / "top_shell.3mf"
    asm_stl = out_dir / "assembly.stl"

    bot_mesh.export(str(bot_stl))
    top_mesh.export(str(top_stl))
    bot_mesh.export(str(bot_3mf), file_type="3mf")
    top_mesh.export(str(top_3mf), file_type="3mf")
    plate_info = export_print_plate_3mf(
        [("bottom_shell", bot_mesh, "bottom_shell"), ("top_shell", top_mesh, "top_shell")],
        out_dir / "print_plate.3mf",
    )
    trimesh.util.concatenate([bot_mesh, top_mesh]).export(str(asm_stl))

    exploded_png: str | None = None
    preview_png: str | None = None
    if p.render_static_pngs:
        explode_parts: list[tuple[str, trimesh.Trimesh, tuple[int, int, int], float]] = [
            ("bottom_shell", bot_mesh, (100, 116, 139), -18.0)
        ]
        step_z = 16.0
        for idx, (bid, bmesh, col) in enumerate(board_visual_entries):
            explode_parts.append((bid, bmesh, col, idx * step_z))
        explode_parts.append(("top_shell", top_mesh, (148, 163, 184), len(board_visual_entries) * step_z + 14.0))

        exploded_png = render_exploded_view_png(
            explode_parts,
            out_dir / "multiboard_exploded_view.png",
            title=f"JigCraft 多板装配爆炸图 — {working_assembly.assembly_name} ({len(ordered_boards)} 层)",
        )
        preview_png = _render_multiboard_preview_png(
            working_assembly.assembly_name,
            p.style,
            report,
            bot_mesh,
            top_mesh,
            board_visual_entries,
            total_int_vol,
            out_dir / "multiboard_preview.png",
        )
    bom_md, bom_csv, bom_rows = _write_multiboard_bom(
        working_assembly.assembly_name,
        report,
        p.fastener_type,
        bot_mesh,
        top_mesh,
        out_dir,
    )

    overall_ok = (
        report.ok
        and total_int_vol <= 0.01
        and all(mq.is_watertight for mq in mesh_qualities)
    )
    return MultiBoardShellResult(
        ok=overall_ok,
        assembly_name=working_assembly.assembly_name,
        style=p.style,
        board_count=len(ordered_boards),
        outer_extents_mm=(round(odx, 2), round(ody, 2), round(odz, 2)),
        parting_z_mm=round(z_split, 3),
        stackup_report=report,
        bottom_shell_stl=str(bot_stl),
        top_shell_stl=str(top_stl),
        assembly_stl=str(asm_stl),
        bottom_shell_3mf=str(bot_3mf),
        top_shell_3mf=str(top_3mf),
        board_stl_paths=board_stl_paths,
        board_glb_paths=board_glb_paths,
        board_real_3d_flags=board_real_3d_flags,
        preview_png=preview_png,
        exploded_view_png=exploded_png,
        mechanical_bom_md=bom_md,
        mechanical_bom_csv=bom_csv,
        mechanical_bom_rows=bom_rows,
        total_interference_volume_mm3=round(total_int_vol, 4),
        clashes=clashes,
        mesh_qualities=mesh_qualities,
        warnings=extra_warnings,
        print_plate_3mf=plate_info["path"],
        print_profile_meta=p_settings,
    )


def build_demo_multiboard_payload() -> dict[str, Any]:
    """返回开箱即用的双板演示叠层配置（主板 + 同轴 OLED 显示顶板）。"""
    from jigcraft.ir.models import BoardOutline, ComponentRecord, MountingHole

    main_dut = DutIR(
        project_name="Demo_MainBoard",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (60.0, 0.0), (60.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 60.0, 40.0),
            width_mm=60.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[
            MountingHole(id="H1", x_mm=4.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="H2", x_mm=56.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="H3", x_mm=56.0, y_mm=36.0, diameter_mm=3.2),
            MountingHole(id="H4", x_mm=4.0, y_mm=36.0, diameter_mm=3.2),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                name="MCU_ESP32",
                footprint="QFN-48",
                side="top",
                x_mm=30.0,
                y_mm=20.0,
                bbox_mm=(23.0, 13.0, 37.0, 27.0),
                height_mm=3.2,
                height_source="package_table",
            ),
            ComponentRecord(
                primitive_id="c_cap1",
                designator="C1",
                name="CAP_ELEC_470uF",
                footprint="CAP-AE-8x10",
                side="top",
                x_mm=16.0,
                y_mm=26.0,
                bbox_mm=(12.0, 22.0, 20.0, 30.0),
                height_mm=6.2,
                height_source="package_table",
            ),
            ComponentRecord(
                primitive_id="c_usb1",
                designator="J1",
                name="USB-C",
                footprint="USB-C-16P",
                side="top",
                x_mm=2.5,
                y_mm=20.0,
                bbox_mm=(0.0, 15.5, 6.5, 24.5),
                height_mm=3.3,
                height_source="package_table",
                semantic_role="connector",
            ),
        ],
    )

    top_dut = DutIR(
        project_name="Demo_DisplayTop",
        source_mode="synthetic",
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (60.0, 0.0), (60.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 60.0, 40.0),
            width_mm=60.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
        mounting_holes=[
            MountingHole(id="TH1", x_mm=4.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="TH2", x_mm=56.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="TH3", x_mm=56.0, y_mm=36.0, diameter_mm=3.2),
            MountingHole(id="TH4", x_mm=4.0, y_mm=36.0, diameter_mm=3.2),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_oled",
                designator="OLED1",
                name="OLED_0.96_I2C",
                footprint="OLED-128X64",
                side="top",
                x_mm=30.0,
                y_mm=22.0,
                bbox_mm=(16.0, 12.0, 44.0, 32.0),
                height_mm=2.4,
                height_source="package_table",
            ),
            ComponentRecord(
                primitive_id="c_led1",
                designator="LED1",
                name="WS2812B",
                footprint="LED-5050",
                side="top",
                x_mm=48.0,
                y_mm=12.0,
                bbox_mm=(45.5, 9.5, 50.5, 14.5),
                height_mm=1.6,
                height_source="package_table",
                semantic_role="led",
            ),
            ComponentRecord(
                primitive_id="c_sw1",
                designator="SW1",
                name="TACT_KEY",
                footprint="KEY-SMD-6x6",
                side="top",
                x_mm=12.0,
                y_mm=12.0,
                bbox_mm=(9.0, 9.0, 15.0, 15.0),
                height_mm=3.5,
                height_source="package_table",
            ),
            ComponentRecord(
                primitive_id="c_hdr",
                designator="P1",
                name="PIN_HDR_BOT",
                footprint="HDR-1x4",
                side="bottom",
                x_mm=48.0,
                y_mm=24.0,
                bbox_mm=(46.0, 19.0, 50.0, 29.0),
                height_mm=2.5,
                height_source="package_table",
                semantic_role="header",
            ),
        ],
    )

    return {
        "assembly_name": "Demo_2Board_Stack",
        "safety_margin_mm": 1.0,
        "boards": [
            {
                "board_id": "main_board",
                "label": "主板 (MainBoard 60×40)",
                "role": "main",
                "mount_target": "bottom_shell",
                "dut_ir": main_dut.model_dump(),
            },
            {
                "board_id": "display_top",
                "label": "显示按键顶板 (DisplayTop 60×40)",
                "role": "display_top",
                "mount_target": "standoff_stack",
                "dut_ir": top_dut.model_dump(),
                "mate": {
                    "kind": "auto_hole_match",
                    "ref_board_id": "main_board",
                    "standoff_mm": 5.0,  # 故意设 5mm 以演示 C1(6.2mm) 碰撞检出与一键推荐 8mm 铜柱！
                    "dx_mm": 0.0,
                    "dy_mm": 0.0,
                    "rot_z_deg": 0.0,
                    "flip_180": False,
                },
            },
        ],
    }
