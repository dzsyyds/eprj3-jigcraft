"""面向 FDM 3D 打印的 DFAM 自动摆盘优化（最小化悬垂面积与最大化热床贴合）。"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import trimesh
from pydantic import BaseModel


class DfamOrientationResult(BaseModel):
    """单个零件的打印朝向优化结果与前后对比指标。"""

    part_name: str
    source_stl: str
    printable_stl: str
    rotation_euler_deg: tuple[float, float, float]
    original_overhang_area_mm2: float
    optimized_overhang_area_mm2: float
    overhang_reduction_pct: float
    original_bed_contact_area_mm2: float
    optimized_bed_contact_area_mm2: float
    rotated: bool


def evaluate_orientation(
    mesh: trimesh.Trimesh,
    overhang_angle_deg: float = 45.0,
) -> tuple[float, float, float]:
    """评估当前朝向（落地 min_z=0 后）的悬垂面积、热床贴合面积与总高度。"""
    if len(mesh.faces) == 0 or mesh.bounds is None:
        return 0.0, 0.0, 0.0
    m = mesh.copy()
    z_min = float(m.bounds[0][2])
    m.apply_translation([0.0, 0.0, -z_min])

    fc_z = m.triangles_center[:, 2]
    fn_z = m.face_normals[:, 2]
    fa = m.area_faces

    bed_contact = float(fa[(fc_z <= 0.15) & (fn_z < -0.95)].sum())
    nz_thresh = -math.cos(math.radians(overhang_angle_deg))
    overhang = float(fa[(fc_z > 0.25) & (fn_z < nz_thresh)].sum())
    z_height = float(m.bounds[1][2] - m.bounds[0][2])
    return overhang, bed_contact, z_height


def _rotation_matrix_to_down(normal: np.ndarray) -> np.ndarray:
    n = np.asarray(normal, dtype=np.float64)
    n_norm = float(np.linalg.norm(n))
    if n_norm < 1e-8:
        return np.eye(4)
    n /= n_norm
    target = np.array([0.0, 0.0, -1.0], dtype=np.float64)
    dot = float(np.clip(np.dot(n, target), -1.0, 1.0))
    if dot > 0.9999:
        return np.eye(4)
    if dot < -0.9999:
        return trimesh.transformations.rotation_matrix(math.pi, [1.0, 0.0, 0.0])
    axis = np.cross(n, target)
    angle = math.acos(dot)
    return trimesh.transformations.rotation_matrix(angle, axis)


def _score(overhang: float, bed: float, z_h: float) -> float:
    return overhang * 3.0 - bed * 1.2 + z_h * 0.5


def optimize_print_orientation(
    mesh: trimesh.Trimesh,
    part_name: str,
    source_stl: str | Path,
    printable_stl: str | Path,
    overhang_angle_deg: float = 45.0,
) -> DfamOrientationResult:
    """从正交与主平面候选朝向中选择悬垂最小、热床最稳的打印姿态并导出。"""
    if len(mesh.faces) == 0 or mesh.bounds is None:
        raise ValueError(
            f"零件 {part_name} 网格为空（0 个三角面片）：可能是自定义 scale 过小或分型面 Z 切空了该壳体，请留空 scale 自动适配或检查模型朝向"
        )
    orig_over, orig_bed, orig_zh = evaluate_orientation(mesh, overhang_angle_deg)
    orig_score = _score(orig_over, orig_bed, orig_zh)

    axis_candidates: list[tuple[tuple[float, float, float], np.ndarray]] = [
        ((0.0, 0.0, 0.0), np.eye(4)),
        ((180.0, 0.0, 0.0), trimesh.transformations.rotation_matrix(math.pi, [1.0, 0.0, 0.0])),
        ((90.0, 0.0, 0.0), trimesh.transformations.rotation_matrix(math.pi * 0.5, [1.0, 0.0, 0.0])),
        ((-90.0, 0.0, 0.0), trimesh.transformations.rotation_matrix(-math.pi * 0.5, [1.0, 0.0, 0.0])),
        ((0.0, 90.0, 0.0), trimesh.transformations.rotation_matrix(math.pi * 0.5, [0.0, 1.0, 0.0])),
        ((0.0, -90.0, 0.0), trimesh.transformations.rotation_matrix(-math.pi * 0.5, [0.0, 1.0, 0.0])),
    ]

    # 额外补充面积最大的前 4 个平面法向朝下候选
    try:
        top_faces = np.argsort(mesh.area_faces)[::-1][:4]
        for fi in top_faces:
            mat = _rotation_matrix_to_down(mesh.face_normals[fi])
            euler = tuple(round(math.degrees(v), 1) for v in trimesh.transformations.euler_from_matrix(mat))
            axis_candidates.append(((float(euler[0]), float(euler[1]), float(euler[2])), mat))
    except Exception:
        pass

    best_euler = (0.0, 0.0, 0.0)
    best_mat = np.eye(4)
    best_over, best_bed, best_score = orig_over, orig_bed, orig_score

    for euler, mat in axis_candidates[1:]:
        cand = mesh.copy()
        cand.apply_transform(mat)
        over, bed, zh = evaluate_orientation(cand, overhang_angle_deg)
        sc = _score(over, bed, zh)
        if bed >= 1.0 and sc < best_score and (orig_score - sc) > max(2.0, abs(orig_score) * 0.05):
            best_score = sc
            best_euler = euler
            best_mat = mat
            best_over = over
            best_bed = bed

    rotated = best_euler != (0.0, 0.0, 0.0)
    out_mesh = mesh.copy()
    if rotated:
        out_mesh.apply_transform(best_mat)
    # 落地 min_z = 0，便于切片器直接放置热床
    out_mesh.apply_translation([0.0, 0.0, -float(out_mesh.bounds[0][2])])

    out_path = Path(printable_stl)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_mesh.export(str(out_path))

    red_pct = 0.0
    if orig_over > 1e-6:
        red_pct = round(max(0.0, (orig_over - best_over) / orig_over * 100.0), 1)

    return DfamOrientationResult(
        part_name=part_name,
        source_stl=str(source_stl),
        printable_stl=str(out_path),
        rotation_euler_deg=best_euler,
        original_overhang_area_mm2=round(orig_over, 2),
        optimized_overhang_area_mm2=round(best_over, 2),
        overhang_reduction_pct=red_pct,
        original_bed_contact_area_mm2=round(orig_bed, 2),
        optimized_bed_contact_area_mm2=round(best_bed, 2),
        rotated=rotated,
    )
