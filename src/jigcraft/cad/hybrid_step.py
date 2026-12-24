"""混合 Mesh-to-STEP 导出器：解析 B-Rep PCB 骨架 + OCP 缝合外部外壳网格。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import build123d as bd
import numpy as np
import trimesh
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_Sewing,
)
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

from jigcraft.ir.models import DutIR


def _simplify_for_step(mesh: trimesh.Trimesh, max_faces: int) -> trimesh.Trimesh:
    if len(mesh.faces) <= max_faces:
        return mesh
    try:
        simplified = mesh.simplify_quadric_decimation(face_count=max_faces)
        if len(simplified.faces) >= 4:
            return simplified
    except Exception:
        pass
    try:
        import fast_simplification

        v, f = fast_simplification.simplify(
            np.asarray(mesh.vertices, dtype=np.float32),
            np.asarray(mesh.faces, dtype=np.int32),
            target_count=max_faces,
        )
        return trimesh.Trimesh(vertices=v, faces=f, process=True)
    except Exception:
        return mesh


def _count_subshapes(shape: TopoDS_Shape, kind: Any) -> int:
    exp = TopExp_Explorer(shape, kind)
    cnt = 0
    while exp.More():
        cnt += 1
        exp.Next()
    return cnt


def _mesh_to_ocp_shape(mesh: trimesh.Trimesh, max_faces: int = 800) -> tuple[TopoDS_Shape, int, bool]:
    """将三角网格通过 OCP 缝合 + 共面合并转为 B-Rep Shell/Solid。"""
    m = _simplify_for_step(mesh, max_faces)
    verts = np.asarray(m.vertices, dtype=np.float64)
    faces = np.asarray(m.faces, dtype=np.int64)

    sewing = BRepBuilderAPI_Sewing(1e-2)
    added = 0
    for f in faces:
        p0, p1, p2 = verts[f[0]], verts[f[1]], verts[f[2]]
        area2 = float(np.linalg.norm(np.cross(p1 - p0, p2 - p0)))
        if area2 < 1e-7:
            continue
        poly = BRepBuilderAPI_MakePolygon()
        poly.Add(gp_Pnt(float(p0[0]), float(p0[1]), float(p0[2])))
        poly.Add(gp_Pnt(float(p1[0]), float(p1[1]), float(p1[2])))
        poly.Add(gp_Pnt(float(p2[0]), float(p2[1]), float(p2[2])))
        poly.Close()
        if not poly.IsDone():
            continue
        mk_face = BRepBuilderAPI_MakeFace(poly.Wire(), True)
        if not mk_face.IsDone():
            continue
        sewing.Add(mk_face.Face())
        added += 1

    if added == 0:
        raise ValueError("网格无有效三角面，无法缝合为 OCP STEP 实体。")

    sewing.Perform()
    sewed = sewing.SewedShape()

    unified = sewed
    try:
        up = ShapeUpgrade_UnifySameDomain(sewed, True, True, False)
        up.Build()
        if up.Shape() is not None and not up.Shape().IsNull():
            unified = up.Shape()
    except Exception:
        unified = sewed

    is_solid = False
    out_shape: TopoDS_Shape = unified
    shell_exp = TopExp_Explorer(unified, TopAbs_SHELL)
    if shell_exp.More():
        shell = TopoDS.Shell(shell_exp.Current())
        mk_solid = BRepBuilderAPI_MakeSolid(shell)
        if mk_solid.IsDone():
            out_shape = mk_solid.Solid()
            is_solid = True

    face_count = _count_subshapes(out_shape, TopAbs_FACE)
    return out_shape, face_count, is_solid


def _build_pcb_brep_skeleton(dut_ir: DutIR) -> TopoDS_Shape:
    """构建精确解析 B-Rep PCB 基板与器件包络骨架。"""
    pts = [(float(x), float(y)) for x, y in dut_ir.outline.points_mm]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    pcb_t = max(0.4, float(dut_ir.outline.thickness_mm))

    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XY):
            with bd.BuildLine():
                bd.Polyline(*pts, close=True)
            bd.make_face()
        bd.extrude(amount=pcb_t)

        for hole in dut_ir.mounting_holes:
            r = max(0.5, float(hole.diameter_mm) * 0.5)
            with bd.Locations((hole.x_mm, hole.y_mm, -0.5)):
                bd.Cylinder(
                    radius=r,
                    height=pcb_t + 1.0,
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                    mode=bd.Mode.SUBTRACT,
                )

        for comp in dut_ir.components:
            if comp.bbox_mm is None or comp.height_mm <= 0.1:
                continue
            bx0, by0, bx1, by1 = comp.bbox_mm
            sx = max(0.4, bx1 - bx0)
            sy = max(0.4, by1 - by0)
            cx = (bx0 + bx1) * 0.5
            cy = (by0 + by1) * 0.5
            z0 = pcb_t if comp.side == "top" else -float(comp.height_mm)
            with bd.Locations((cx, cy, z0)):
                bd.Box(
                    sx,
                    sy,
                    max(0.2, float(comp.height_mm)),
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                    mode=bd.Mode.ADD,
                )

    return bp.part.wrapped


def export_hybrid_assembly_step(
    dut_ir: DutIR,
    bottom_stl: str | Path,
    top_stl: str | Path,
    out_step: str | Path,
    *,
    max_faces_per_shell: int = 800,
) -> dict[str, Any]:
    """导出混合装配 STEP（解析 B-Rep PCB 骨架 + OCP 缝合上下壳体）并执行回读校验。"""
    out_path = Path(out_step)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    pcb_shape = _build_pcb_brep_skeleton(dut_ir)
    bot_mesh = trimesh.load(str(bottom_stl), force="mesh")
    top_mesh = trimesh.load(str(top_stl), force="mesh")

    bot_shape, bot_faces, bot_is_solid = _mesh_to_ocp_shape(bot_mesh, max_faces=max_faces_per_shell)
    top_shape, top_faces, top_is_solid = _mesh_to_ocp_shape(top_mesh, max_faces=max_faces_per_shell)

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    builder.Add(compound, pcb_shape)
    builder.Add(compound, bot_shape)
    builder.Add(compound, top_shape)

    writer = STEPControl_Writer()
    writer.Transfer(compound, STEPControl_AsIs)
    status = writer.Write(str(out_path))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"STEPControl_Writer failed with status={status} for {out_path}")

    step_bytes = out_path.stat().st_size

    reader = STEPControl_Reader()
    read_status = reader.ReadFile(str(out_path))
    read_ok = read_status == IFSelect_RetDone and step_bytes > 1000
    rt_solids = 0
    rt_shells = 0
    if read_ok:
        reader.TransferRoots()
        rt_shape = reader.OneShape()
        rt_solids = _count_subshapes(rt_shape, TopAbs_SOLID)
        rt_shells = _count_subshapes(rt_shape, TopAbs_SHELL)

    return {
        "step_path": str(out_path),
        "step_bytes": step_bytes,
        "pcb_brep_analytical": True,
        "bottom_faces": bot_faces,
        "top_faces": top_faces,
        "bottom_is_solid": bot_is_solid,
        "top_is_solid": top_is_solid,
        "roundtrip_solids": rt_solids,
        "roundtrip_shells": rt_shells,
        "read_ok": read_ok,
    }
