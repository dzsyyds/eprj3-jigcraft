"""异形外壳 / 翻模模具的独立几何核验（不复用构建期避让实体，判据可失败）。

与 ``verify_form_interference`` 的区别：构建期会用"避让盒"把器件挖掉，再用同一组盒子检查必然为 0，
属于同义反复。本模块只读取最终导出的 STL 网格与 DutIR 的真实器件几何，从外部独立判定：

L1 拓扑    : 每个壳体水密且为单一连通实体。
L2 装配    : 真实 PCB/器件本体与壳体零干涉；器件外扩 ``min_gap`` 后仍零干涉（最小间隙）；
             侧插接口插口截面沿板边法线射线零遮挡；LED 正上方射线零遮挡；
             上壳沿 +Z 抽离、PCB 沿 +Z 取出全程零碰撞（不被卡死）；壁厚采样。
L3 模具    : 型腔贴合度（主模型外侧点落在模具实体内 / 内侧点不在模具内）、
             上下模拔模倒扣面积占比、浇口/排气孔竖直通道与型腔连通。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import manifold3d
import numpy as np
import trimesh
from pydantic import BaseModel, Field
from shapely.geometry import Point
from shapely.geometry import Polygon as ShapelyPolygon

from jigcraft.cad.mold_engine import FormShellParams, FormShellResult, manifold_to_trimesh, trimesh_to_manifold
from jigcraft.ir.models import DutIR

_EDGE_NORMALS: dict[str, tuple[float, float]] = {
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
    "bottom": (0.0, -1.0),
    "top": (0.0, 1.0),
}


class VerifyCheck(BaseModel):
    """单项核验结果。"""

    name: str
    layer: str
    passed: bool
    severity: str = "error"  # error 计入 ok；warning 仅提示
    value: Any = None
    threshold: Any = None
    detail: str = ""


class FormVerifyReport(BaseModel):
    """独立核验总报告。"""

    passed: bool
    checks: list[VerifyCheck] = Field(default_factory=list)

    def failed(self) -> list[VerifyCheck]:
        return [c for c in self.checks if not c.passed and c.severity == "error"]


# ---------------------------------------------------------------- 基础几何


def _load(path: str | Path) -> trimesh.Trimesh:
    m = trimesh.load(str(path), force="mesh")
    if not isinstance(m, trimesh.Trimesh) or m.is_empty:
        raise ValueError(f"无法加载网格: {path}")
    return m


def _mf_volume(mf: manifold3d.Manifold) -> float:
    return float(mf.volume()) if hasattr(mf, "volume") else float(mf.get_properties().volume)


def _box_mf(x0: float, y0: float, z0: float, x1: float, y1: float, z1: float) -> manifold3d.Manifold:
    return manifold3d.Manifold.cube([x1 - x0, y1 - y0, z1 - z0], center=False).translate([x0, y0, z0])


def _pcb_mf(dut_ir: DutIR, grow: float = 0.0) -> manifold3d.Manifold:
    poly = ShapelyPolygon(dut_ir.outline.points_mm)
    if not poly.is_valid:
        poly = poly.buffer(0)
    body = poly.buffer(grow - 0.01)
    for mh in dut_ir.mounting_holes:
        body = body.difference(Point(mh.x_mm, mh.y_mm).buffer(max(0.2, mh.diameter_mm * 0.5 - grow)))
    t = float(dut_ir.outline.thickness_mm)
    m = trimesh.creation.extrude_polygon(body, height=max(0.1, t - 0.02 + 2 * grow))
    m.apply_translation([0.0, 0.0, 0.01 - grow])
    return trimesh_to_manifold(m)


def _component_mfs(dut_ir: DutIR, grow: float = 0.0) -> list[tuple[str, manifold3d.Manifold]]:
    t = float(dut_ir.outline.thickness_mm)
    out: list[tuple[str, manifold3d.Manifold]] = []
    for c in dut_ir.components:
        if c.bbox_mm is None or c.height_mm <= 0:
            continue
        bx0, by0, bx1, by1 = c.bbox_mm
        g = grow
        if c.side == "top":
            z0, z1 = t + 0.01, t + c.height_mm - 0.01 + g
        else:
            z0, z1 = -c.height_mm + 0.01 - g, -0.01
        out.append(
            (c.designator or c.footprint, _box_mf(bx0 + 0.01 - g, by0 + 0.01 - g, z0, bx1 - 0.01 + g, by1 - 0.01 + g, z1))
        )
    return out


def _ray_hits(mesh: trimesh.Trimesh, origins: np.ndarray, dirs: np.ndarray) -> np.ndarray:
    """返回每条射线是否命中网格（布尔数组）。"""
    if len(origins) == 0:
        return np.zeros(0, dtype=bool)
    hit = mesh.ray.intersects_any(ray_origins=origins, ray_directions=dirs)
    return np.asarray(hit, dtype=bool)


# ---------------------------------------------------------------- L1


def _check_topology(name: str, mesh: trimesh.Trimesh) -> VerifyCheck:
    bodies = mesh.split(only_watertight=False)
    n = len(bodies)
    big = [b for b in bodies if abs(float(b.volume)) > 1.0]
    ok = bool(mesh.is_watertight) and len(big) == 1 and n == 1
    return VerifyCheck(
        name=f"{name}.topology",
        layer="L1",
        passed=ok,
        value={"watertight": bool(mesh.is_watertight), "bodies": n},
        threshold={"watertight": True, "bodies": 1},
        detail="" if ok else f"{name} 水密={mesh.is_watertight}，连通实体数={n}（应为 1，否则会有漂浮碎片）",
    )


# ---------------------------------------------------------------- L2


def _check_body_clash(
    dut_ir: DutIR, shells: dict[str, manifold3d.Manifold], grow: float, name: str, tol: float = 1e-3
) -> VerifyCheck:
    targets = [("DUT_PCB", _pcb_mf(dut_ir, 0.0))] + _component_mfs(dut_ir, grow)
    clashes: list[str] = []
    total = 0.0
    for sname, smf in shells.items():
        for tname, tmf in targets:
            v = _mf_volume(smf ^ tmf)
            if v > tol:
                total += v
                clashes.append(f"{sname}x{tname}:{v:.3f}mm3")
    ok = not clashes
    return VerifyCheck(
        name=name,
        layer="L2",
        passed=ok,
        value=round(total, 4),
        threshold=0.0,
        detail="" if ok else "; ".join(clashes[:12]),
    )


def _check_ports(
    dut_ir: DutIR, res: FormShellResult, both: trimesh.Trimesh, allow_misaligned_ports: bool
) -> list[VerifyCheck]:
    checks: list[VerifyCheck] = []
    t = float(dut_ir.outline.thickness_mm)
    comps = {c.designator: c for c in dut_ir.components if c.designator}
    for port in res.ports:
        comp = comps.get(port.designator)
        if not port.aligned:
            checks.append(
                VerifyCheck(
                    name=f"port.{port.designator}.orientation",
                    layer="L2",
                    passed=False,
                    severity="warning" if allow_misaligned_ports else "error",
                    value={"edge": port.edge, "inferred_normal": port.inferred_normal},
                    detail=f"{port.designator} 插口朝向与开孔板边不一致，插头物理上无法插入",
                )
            )
        if comp is None or comp.bbox_mm is None:
            checks.append(
                VerifyCheck(
                    name=f"port.{port.designator}.access",
                    layer="L2",
                    passed=False,
                    detail=f"{port.designator} 在 DutIR 中缺少器件包围盒，无法核验开孔",
                )
            )
            continue
        nx, ny = _EDGE_NORMALS[port.edge]
        bx0, by0, bx1, by1 = comp.bbox_mm
        h = max(0.8, float(comp.height_mm))
        if comp.side == "top":
            zs = np.linspace(t + 0.3, t + h - 0.3, 4) if h > 0.8 else np.array([t + h * 0.5])
        else:
            zs = np.linspace(-h + 0.3, -0.3, 4) if h > 0.8 else np.array([-h * 0.5])
        if port.edge in ("left", "right"):
            inset = min(0.3, max(0.05, (by1 - by0) * 0.25))
            fx = bx0 if port.edge == "left" else bx1
            ss = np.linspace(by0 + inset, by1 - inset, max(3, int((by1 - by0) / 0.8)))
            pts = [(fx + nx * 0.05, s, z) for s in ss for z in zs]
        else:
            inset = min(0.3, max(0.05, (bx1 - bx0) * 0.25))
            fy = by0 if port.edge == "bottom" else by1
            ss = np.linspace(bx0 + inset, bx1 - inset, max(3, int((bx1 - bx0) / 0.8)))
            pts = [(s, fy + ny * 0.05, z) for s in ss for z in zs]
        origins = np.asarray(pts, dtype=float)
        dirs = np.tile(np.array([nx, ny, 0.0]), (len(origins), 1))
        hits = _ray_hits(both, origins, dirs)
        n_hit = int(hits.sum())
        checks.append(
            VerifyCheck(
                name=f"port.{port.designator}.access",
                layer="L2",
                passed=n_hit == 0,
                value={"rays": len(origins), "blocked": n_hit, "edge": port.edge},
                threshold={"blocked": 0},
                detail="" if n_hit == 0 else f"{port.designator} 插口截面 {n_hit}/{len(origins)} 条射线被壳体遮挡",
            )
        )
    return checks


def _check_leds(res: FormShellResult, top: trimesh.Trimesh) -> list[VerifyCheck]:
    checks: list[VerifyCheck] = []
    for led in res.leds:
        r = min(0.8, led.radius_mm * 0.5)
        offs = [(0, 0), (r, 0), (-r, 0), (0, r), (0, -r)]
        origins = np.array([[led.x_mm + dx, led.y_mm + dy, led.z_top_mm + 0.05] for dx, dy in offs])
        dirs = np.tile(np.array([0.0, 0.0, 1.0]), (len(origins), 1))
        n_hit = int(_ray_hits(top, origins, dirs).sum())
        checks.append(
            VerifyCheck(
                name=f"led.{led.designator}.window",
                layer="L2",
                passed=n_hit == 0,
                value={"rays": len(origins), "blocked": n_hit},
                threshold={"blocked": 0},
                detail="" if n_hit == 0 else f"{led.designator} 正上方导光窗被遮挡 {n_hit}/{len(origins)}",
            )
        )
    return checks


def _check_assembly_sweep(
    dut_ir: DutIR, bot: manifold3d.Manifold, top: manifold3d.Manifold, tol: float = 1e-3
) -> list[VerifyCheck]:
    steps = [0.0, 0.3, 1.0, 2.5, 5.0, 10.0, 20.0]
    # 上壳沿 +Z 抽离不得与下壳碰撞
    top_hits = [(dz, _mf_volume(top.translate([0.0, 0.0, dz]) ^ bot)) for dz in steps]
    bad_top = [(dz, round(v, 3)) for dz, v in top_hits if v > tol]
    # PCB+器件（真实本体）沿 +Z 从下壳取出不得被下壳卡住；上壳移开后进行
    board_parts = [_pcb_mf(dut_ir)] + [m for _, m in _component_mfs(dut_ir)]
    board = (
        board_parts[0]
        if len(board_parts) == 1
        else manifold3d.Manifold.batch_boolean(board_parts, manifold3d.OpType.Add)
    )
    bot_hits = [(dz, _mf_volume(board.translate([0.0, 0.0, dz]) ^ bot)) for dz in steps]
    bad_bot = [(dz, round(v, 3)) for dz, v in bot_hits if v > tol]
    # 上壳盖合方向（-Z 方向放下，等价于 PCB 相对上壳沿 -Z）不得与器件碰撞
    cap_hits = [(dz, _mf_volume(board.translate([0.0, 0.0, -dz]) ^ top)) for dz in steps]
    bad_cap = [(dz, round(v, 3)) for dz, v in cap_hits if v > tol]
    return [
        VerifyCheck(
            name="assembly.top_lift",
            layer="L2",
            passed=not bad_top,
            value=bad_top,
            threshold="all dz: 0 mm3",
            detail="" if not bad_top else f"上壳 +Z 抽离与下壳碰撞（dz, mm3）: {bad_top}",
        ),
        VerifyCheck(
            name="assembly.board_insert",
            layer="L2",
            passed=not bad_bot,
            value=bad_bot,
            threshold="all dz: 0 mm3",
            detail="" if not bad_bot else f"PCB 无法从下壳竖直取放（dz, mm3）: {bad_bot}",
        ),
        VerifyCheck(
            name="assembly.cap_close",
            layer="L2",
            passed=not bad_cap,
            value=bad_cap,
            threshold="all dz: 0 mm3",
            detail="" if not bad_cap else f"上壳竖直盖合时与器件碰撞（dz, mm3）: {bad_cap}",
        ),
    ]


def _check_wall(name: str, mesh: trimesh.Trimesh, min_wall_mm: float, samples: int = 800) -> VerifyCheck:
    pts, fidx = trimesh.sample.sample_surface(mesh, samples, seed=7)
    normals = mesh.face_normals[fidx]
    origins = pts - normals * 1e-3
    dirs = -normals
    locs, ray_idx, tri_idx = mesh.ray.intersects_location(origins, dirs, multiple_hits=False)
    if len(ray_idx) == 0:
        return VerifyCheck(name=f"{name}.wall", layer="L2", passed=False, detail="壁厚射线全部未命中（网格法线异常）")
    # 过滤掉拐角/倒角处的垂直切向弦（仅保留命中真正对侧内壁/外壁的射线）
    opposing = np.einsum("ij,ij->i", mesh.face_normals[tri_idx], normals[ray_idx]) < -0.5
    if opposing.any():
        finite = np.linalg.norm(locs[opposing] - origins[ray_idx[opposing]], axis=1)
    else:
        finite = np.linalg.norm(locs - origins[ray_idx], axis=1)
    thin_frac = float((finite < min_wall_mm).mean())
    p5 = float(np.percentile(finite, 5))
    ok = thin_frac <= 0.05
    return VerifyCheck(
        name=f"{name}.wall",
        layer="L2",
        passed=ok,
        value={"p5_mm": round(p5, 3), "min_mm": round(float(finite.min()), 3), "thin_fraction": round(thin_frac, 4)},
        threshold={"thin(<%.2fmm)_fraction" % min_wall_mm: 0.05},
        detail="" if ok else f"{name} 有 {thin_frac:.1%} 采样点壁厚 < {min_wall_mm}mm（FDM 打印易破）",
    )


# ---------------------------------------------------------------- L3


def _check_mold(res: FormShellResult, master: trimesh.Trimesh, mold_type: str) -> list[VerifyCheck]:
    assert res.mold is not None
    m = res.mold
    mb = _load(m.mold_bottom_stl)
    mt = _load(m.mold_top_stl)
    checks: list[VerifyCheck] = [
        _check_topology("mold_bottom", mb),
        _check_topology("mold_top", mt),
    ]
    zp = float(m.parting_z_mm)

    # 型腔贴合：主模型表面外移 0.3mm 的点应落在模具实体中；内移 0.3mm 的点不得在模具实体中
    pts, fidx = trimesh.sample.sample_surface(master, 1200, seed=11)
    nrm = master.face_normals[fidx]
    out_pts = pts + nrm * 0.3
    in_pts = pts - nrm * 0.3
    # 排除分型面过渡带（±0.4mm）及浇口/排气孔通道附近
    holes = [(m.sprue_xy_mm, 5.5)] + [(v, 1.8) for v in m.vent_xys_mm]
    keep = np.abs(pts[:, 2] - zp) > 0.4
    for (hx, hy), hr in holes:
        keep &= np.hypot(out_pts[:, 0] - hx, out_pts[:, 1] - hy) > hr
    in_mold_out = mb.contains(out_pts[keep]) | mt.contains(out_pts[keep])
    in_mold_in = mb.contains(in_pts) | mt.contains(in_pts)
    fit = float(in_mold_out.mean()) if keep.any() else 0.0
    invade = float(in_mold_in.mean())
    checks.append(
        VerifyCheck(
            name="mold.cavity_fidelity",
            layer="L3",
            passed=fit >= 0.96 and invade <= 0.01,
            value={"outside_in_mold": round(fit, 4), "inside_in_mold": round(invade, 4)},
            threshold={"outside_in_mold": ">=0.96", "inside_in_mold": "<=0.01"},
            detail="" if fit >= 0.96 and invade <= 0.01 else "型腔与主模型表面不贴合或模具侵入主模型",
        )
    )

    # 倒扣：分型面以上的朝下表面 / 以下的朝上表面会把模具卡死
    fc = master.triangles_center
    fn = master.face_normals
    fa = master.area_faces
    under_top = (fc[:, 2] > zp + 0.05) & (fn[:, 2] < -0.05)
    under_bot = (fc[:, 2] < zp - 0.05) & (fn[:, 2] > 0.05)
    top_ratio = float(fa[under_top].sum() / max(fa.sum(), 1e-9))
    bot_ratio = float(fa[under_bot].sum() / max(fa.sum(), 1e-9))
    ratio = top_ratio + bot_ratio
    under_pts = fc[under_top | under_bot]
    under_bbox = (
        [round(float(v), 2) for v in np.concatenate([under_pts.min(axis=0), under_pts.max(axis=0)])]
        if len(under_pts) > 0
        else None
    )
    checks.append(
        VerifyCheck(
            name="mold.undercut",
            layer="L3",
            passed=ratio <= 0.01,
            severity="error" if mold_type == "rigid" else "warning",
            value={
                "undercut_area_ratio": round(ratio, 4),
                "top_undercut_ratio": round(top_ratio, 4),
                "bottom_undercut_ratio": round(bot_ratio, 4),
                "undercut_bbox_mm": under_bbox,
                "recommended_draft_deg": 2.0 if ratio > 0.01 else 0.0,
                "mold_type": mold_type,
            },
            threshold={"undercut_area_ratio": "<=0.01"},
            detail=""
            if ratio <= 0.01
            else f"倒扣面积占 {ratio:.1%}（建议拔模斜度 >= 2.0°）：刚性模具无法脱模（硅胶软模可容忍，需人工确认）",
        )
    )

    if getattr(m, "mold_mode", "solid") == "hollow":
        mb_mf = trimesh_to_manifold(mb)
        mt_mf = trimesh_to_manifold(mt)
        overlap_vol = _mf_volume(mb_mf ^ mt_mf)
        b0, b1 = master.bounds
        bbox_cube = _box_mf(float(b0[0]), float(b0[1]), float(b0[2]), float(b1[0]), float(b1[1]), float(b1[2]))
        cast_void = bbox_cube - (mb_mf + mt_mf)
        cast_vol = _mf_volume(cast_void)
        master_vol = abs(float(master.volume))
        vol_ratio = cast_vol / max(master_vol, 1e-6)
        hollow_ok = overlap_vol < 1.0 and 0.85 <= vol_ratio <= 1.18
        checks.append(
            VerifyCheck(
                name="mold.hollow_cast_fidelity",
                layer="L3",
                passed=hollow_ok,
                value={"mold_overlap_mm3": round(overlap_vol, 3), "cast_volume_ratio": round(vol_ratio, 3)},
                threshold={"mold_overlap_mm3": "<1.0", "cast_volume_ratio": "[0.85, 1.18]"},
                detail="" if hollow_ok else f"空心模腔(Core&Cavity)体积比={vol_ratio:.3f}或上下模干涉={overlap_vol:.2f}mm3",
            )
        )

    # 浇口/排气孔连通：从模具顶面竖直向下到主模型表面的通道中不得有模具实体
    top_z = float(max(mt.bounds[1][2], mb.bounds[1][2]))
    bad: list[str] = []
    for label, (hx, hy) in [("sprue", m.sprue_xy_mm)] + [(f"vent{i}", v) for i, v in enumerate(m.vent_xys_mm)]:
        hit = master.ray.intersects_location(
            np.array([[hx, hy, top_z + 5.0]]), np.array([[0.0, 0.0, -1.0]]), multiple_hits=False
        )[0]
        if len(hit) == 0:
            bad.append(f"{label} 正下方没有型腔")
            continue
        zs = np.linspace(float(hit[0][2]) + 0.4, top_z - 0.2, 12)
        line = np.column_stack([np.full_like(zs, hx), np.full_like(zs, hy), zs])
        if (mt.contains(line) | mb.contains(line)).any():
            bad.append(f"{label} 通道被模具实体堵塞")
    checks.append(
        VerifyCheck(
            name="mold.sprue_vent_path",
            layer="L3",
            passed=not bad,
            value=bad,
            detail="; ".join(bad),
        )
    )
    return checks


# ---------------------------------------------------------------- 总入口


def verify_form_result(dut_ir: DutIR, res: FormShellResult, params: FormShellParams) -> FormVerifyReport:
    bot = _load(res.bottom_shell_stl)
    top = _load(res.top_shell_stl)
    bot_mf = trimesh_to_manifold(bot)
    top_mf = trimesh_to_manifold(top)
    shells = {"bottom_shell": bot_mf, "top_shell": top_mf}
    both = manifold_to_trimesh(bot_mf + top_mf)

    checks: list[VerifyCheck] = [_check_topology("bottom_shell", bot), _check_topology("top_shell", top)]
    checks.append(_check_body_clash(dut_ir, shells, 0.0, "clash.real_bodies"))
    checks.append(_check_body_clash(dut_ir, shells, 0.1, "clash.min_gap_0.1mm"))
    checks.extend(_check_ports(dut_ir, res, both, params.allow_misaligned_ports))
    if params.led_windows:
        checks.extend(_check_leds(res, top))
    checks.extend(_check_assembly_sweep(dut_ir, bot_mf, top_mf))
    min_wall = 0.8
    checks.append(_check_wall("bottom_shell", bot, min_wall))
    checks.append(_check_wall("top_shell", top, min_wall))
    if res.mold is not None:
        master_path = {
            "outer": res.outer_master_stl,
            "top": res.top_shell_stl,
            "bottom": res.bottom_shell_stl,
        }[res.mold.target]
        checks.extend(_check_mold(res, _load(master_path), params.mold_type))

    passed = all(c.passed for c in checks if c.severity == "error")
    return FormVerifyReport(passed=passed, checks=checks)
