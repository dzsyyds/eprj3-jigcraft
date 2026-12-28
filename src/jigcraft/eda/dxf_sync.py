"""ECAD ↔ MCAD DXF 反向同步与净距校验器。

读取机械工程师在 SolidWorks / AutoCAD 中修改后的 1:1 DXF（BOARD_OUTLINE 与 MOUNTING_HOLES），
与既有 DutIR 进行几何 Diff 与边缘/孔距净距校验，支持：
1. 离线更新 DutIR 并重新生成 3D 治具/外壳模型与干涉报告；
2. 在线通过 lceda-pro CLI 将新板框与安装孔同步到嘉立创EDA（克隆或指定 PCB）并执行 PCB_Drc 校验。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

import ezdxf
from pydantic import BaseModel, Field
from shapely.geometry import Point, Polygon as ShapelyPolygon
from shapely.geometry.polygon import orient

from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.lceda_client import LcedaClient
from jigcraft.ir.models import BoardOutline, DutIR, MountingHole
from jigcraft.solver.dft_planner import plan_probes

MM_TO_MIL = 1.0 / 0.0254


class HoleChange(BaseModel):
    """安装孔变更记录。"""

    kind: Literal["added", "removed", "moved"]
    hole_id: str
    old_xy_mm: tuple[float, float] | None = None
    new_xy_mm: tuple[float, float] | None = None
    diameter_mm: float
    delta_mm: tuple[float, float] | None = None


class ClearanceViolation(BaseModel):
    """改版后焊盘/器件与新板框或新安装孔的净距违规。"""

    kind: Literal[
        "pad_outside_board",
        "pad_edge_clearance",
        "pad_hole_clash",
        "comp_outside_board",
    ]
    primitive_id: str
    designator: str = ""
    net: str = ""
    distance_mm: float
    message: str


class DxfSyncDiff(BaseModel):
    """DXF 反向同步几何差异与净距违规报告。"""

    outline_changed: bool
    old_bbox_mm: tuple[float, float, float, float]
    new_bbox_mm: tuple[float, float, float, float]
    delta_width_mm: float
    delta_height_mm: float
    new_outline_points_mm: list[tuple[float, float]]
    hole_changes: list[HoleChange] = Field(default_factory=list)
    clearance_violations: list[ClearanceViolation] = Field(default_factory=list)


class DxfSyncResult(BaseModel):
    """DXF 反向同步总结果。"""

    ok: bool
    diff: DxfSyncDiff
    updated_ir_path: str | None = None
    live_pcb_uuid: str | None = None
    live_pcb_name: str | None = None
    drc_passed: bool | None = None
    drc_violations: int | None = None
    drc_details: list[Any] = Field(default_factory=list)
    regenerated_cad_dir: str | None = None


def _clean_ring_points(raw_pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for x, y in raw_pts:
        fx, fy = round(float(x), 4), round(float(y), 4)
        if not pts or (abs(fx - pts[-1][0]) > 1e-5 or abs(fy - pts[-1][1]) > 1e-5):
            pts.append((fx, fy))
    if len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) <= 1e-5 and abs(pts[0][1] - pts[-1][1]) <= 1e-5:
        pts.pop()
    if len(pts) < 3:
        raise ValueError(f"DXF 板框顶点数不足 (<3): {pts}")
    poly = ShapelyPolygon(pts)
    if not poly.is_valid:
        poly = poly.buffer(0)
    ccw = orient(poly, sign=1.0)
    coords = [(round(float(x), 4), round(float(y), 4)) for x, y in list(ccw.exterior.coords)[:-1]]
    return coords


def parse_dxf_geometry(dxf_path: str | Path) -> tuple[list[tuple[float, float]], list[tuple[float, float, float]]]:
    """从 DXF 中解析 BOARD_OUTLINE 多边形与板内 DUT 安装孔 (x, y, dia_mm)。"""
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()

    outline_candidates: list[tuple[float, list[tuple[float, float]]]] = []
    fallback_candidates: list[tuple[float, list[tuple[float, float]]]] = []

    for ent in msp:
        dxftype = ent.dxftype()
        layer = str(getattr(ent.dxf, "layer", "")).upper()
        pts: list[tuple[float, float]] = []
        if dxftype == "LWPOLYLINE":
            pts = [(float(p[0]), float(p[1])) for p in ent.get_points("xy")]
        elif dxftype == "POLYLINE":
            pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in ent.vertices]
        else:
            continue
        if len(pts) < 3:
            continue
        try:
            poly = ShapelyPolygon(pts)
            area = abs(float(poly.area))
        except Exception:
            continue
        if area <= 1e-3:
            continue
        if layer == "BOARD_OUTLINE":
            outline_candidates.append((area, pts))
        else:
            fallback_candidates.append((area, pts))

    chosen = outline_candidates or fallback_candidates
    if not chosen:
        raise ValueError(f"DXF 中未找到有效的 BOARD_OUTLINE 闭合轮廓: {dxf_path}")
    chosen.sort(key=lambda item: item[0], reverse=True)
    outline_pts = _clean_ring_points(chosen[0][1])
    outline_poly = ShapelyPolygon(outline_pts)

    # 提取安装孔，严格过滤掉板框外围的治具托盘四角 M3 锁紧孔
    holes: list[tuple[float, float, float]] = []
    for ent in msp:
        if ent.dxftype() != "CIRCLE":
            continue
        layer = str(getattr(ent.dxf, "layer", "")).upper()
        if layer not in ("DUT_MOUNTING_HOLES", "MOUNTING_HOLES"):
            continue
        cx = round(float(ent.dxf.center.x), 4)
        cy = round(float(ent.dxf.center.y), 4)
        dia = round(float(ent.dxf.radius) * 2.0, 4)
        if layer == "DUT_MOUNTING_HOLES" or outline_poly.contains(Point(cx, cy)):
            holes.append((cx, cy, dia))

    return outline_pts, holes


def apply_dxf_to_ir(
    dut_ir: DutIR,
    dxf_path: str | Path,
    min_edge_clearance_mm: float = 0.30,
) -> tuple[DutIR, DxfSyncDiff]:
    """将 DXF 几何变更应用到 DutIR 副本，并执行焊盘/孔距净距检查。"""
    new_pts, new_holes_raw = parse_dxf_geometry(dxf_path)
    new_poly = ShapelyPolygon(new_pts)
    old_poly = ShapelyPolygon(dut_ir.outline.points_mm)

    n_min_x, n_min_y, n_max_x, n_max_y = (round(float(v), 4) for v in new_poly.bounds)
    new_bbox = (n_min_x, n_min_y, n_max_x, n_max_y)
    new_w = round(n_max_x - n_min_x, 4)
    new_h = round(n_max_y - n_min_y, 4)

    sym_diff_area = float(old_poly.symmetric_difference(new_poly).area)
    outline_changed = sym_diff_area > 0.01

    # 贪心最近邻匹配安装孔变化 (<= 5.0 mm 视为同孔移动)
    old_holes = list(dut_ir.mounting_holes)
    matched_old: set[int] = set()
    matched_new: set[int] = set()
    hole_changes: list[HoleChange] = []
    updated_holes: list[MountingHole] = []

    pairs: list[tuple[float, int, int]] = []
    for oi, oh in enumerate(old_holes):
        for ni, (nx, ny, _) in enumerate(new_holes_raw):
            dist = math.hypot(nx - oh.x_mm, ny - oh.y_mm)
            if dist <= 5.0:
                pairs.append((dist, oi, ni))
    pairs.sort(key=lambda item: item[0])

    for dist, oi, ni in pairs:
        if oi in matched_old or ni in matched_new:
            continue
        matched_old.add(oi)
        matched_new.add(ni)
        oh = old_holes[oi]
        nx, ny, ndia = new_holes_raw[ni]
        updated_holes.append(
            MountingHole(
                id=oh.id,
                x_mm=nx,
                y_mm=ny,
                diameter_mm=ndia,
                plated=oh.plated,
                source=oh.source,
            )
        )
        if dist > 0.05 or abs(ndia - oh.diameter_mm) > 0.05:
            hole_changes.append(
                HoleChange(
                    kind="moved",
                    hole_id=oh.id,
                    old_xy_mm=(oh.x_mm, oh.y_mm),
                    new_xy_mm=(nx, ny),
                    diameter_mm=ndia,
                    delta_mm=(round(nx - oh.x_mm, 4), round(ny - oh.y_mm, 4)),
                )
            )

    for oi, oh in enumerate(old_holes):
        if oi not in matched_old:
            hole_changes.append(
                HoleChange(
                    kind="removed",
                    hole_id=oh.id,
                    old_xy_mm=(oh.x_mm, oh.y_mm),
                    diameter_mm=oh.diameter_mm,
                )
            )

    next_idx = len(old_holes) + 1
    for ni, (nx, ny, ndia) in enumerate(new_holes_raw):
        if ni not in matched_new:
            hid = f"MH_DXF_{next_idx}"
            next_idx += 1
            updated_holes.append(
                MountingHole(id=hid, x_mm=nx, y_mm=ny, diameter_mm=ndia, plated=False, source="hole")
            )
            hole_changes.append(
                HoleChange(
                    kind="added",
                    hole_id=hid,
                    new_xy_mm=(nx, ny),
                    diameter_mm=ndia,
                )
            )

    # 净距检查：焊盘出界 / 板边净距不足 / 与安装孔干涉
    violations: list[ClearanceViolation] = []
    for pad in dut_ir.pads:
        pt = Point(pad.x_mm, pad.y_mm)
        pad_r = max(pad.width_mm, pad.height_mm) * 0.5
        if not new_poly.contains(pt):
            dist_out = round(-float(new_poly.exterior.distance(pt)), 4)
            violations.append(
                ClearanceViolation(
                    kind="pad_outside_board",
                    primitive_id=pad.primitive_id,
                    designator=pad.designator,
                    net=pad.net,
                    distance_mm=dist_out,
                    message=f"焊盘 {pad.designator}.{pad.pad_number} ({pad.net}) 已超出新板框 ({dist_out:.2f} mm)",
                )
            )
        else:
            edge_clr = round(float(new_poly.exterior.distance(pt)) - pad_r, 4)
            if edge_clr < min_edge_clearance_mm:
                violations.append(
                    ClearanceViolation(
                        kind="pad_edge_clearance",
                        primitive_id=pad.primitive_id,
                        designator=pad.designator,
                        net=pad.net,
                        distance_mm=edge_clr,
                        message=(
                            f"焊盘 {pad.designator}.{pad.pad_number} ({pad.net}) 距新板边仅 {edge_clr:.2f} mm "
                            f"(< {min_edge_clearance_mm:.2f} mm)"
                        ),
                    )
                )

        for mh in updated_holes:
            hole_clr = round(math.hypot(pad.x_mm - mh.x_mm, pad.y_mm - mh.y_mm) - mh.diameter_mm * 0.5 - pad_r, 4)
            if hole_clr < 0.25:
                violations.append(
                    ClearanceViolation(
                        kind="pad_hole_clash",
                        primitive_id=pad.primitive_id,
                        designator=pad.designator,
                        net=pad.net,
                        distance_mm=hole_clr,
                        message=(
                            f"焊盘 {pad.designator}.{pad.pad_number} ({pad.net}) 与安装孔 {mh.id} "
                            f"净距仅 {hole_clr:.2f} mm (< 0.25 mm)"
                        ),
                    )
                )

    updated_ir = dut_ir.model_copy(
        deep=True,
        update={
            "outline": BoardOutline(
                points_mm=new_pts,
                bbox_mm=new_bbox,
                width_mm=new_w,
                height_mm=new_h,
                thickness_mm=dut_ir.outline.thickness_mm,
            ),
            "mounting_holes": updated_holes,
        },
    )

    diff = DxfSyncDiff(
        outline_changed=outline_changed,
        old_bbox_mm=dut_ir.outline.bbox_mm,
        new_bbox_mm=new_bbox,
        delta_width_mm=round(new_w - dut_ir.outline.width_mm, 4),
        delta_height_mm=round(new_h - dut_ir.outline.height_mm, 4),
        new_outline_points_mm=new_pts,
        hole_changes=hole_changes,
        clearance_violations=violations,
    )
    return updated_ir, diff


_LIVE_SYNC_CLONE_JS = r"""
const projectUuid = ARGS.projectUuid;
const pcbName = ARGS.pcbName;
let dutPcbUuid = ARGS.dutPcbUuid || null;

let curProj = null;
try { curProj = await eda.dmt_Project.getCurrentProjectInfo(); } catch (_) {}
if (projectUuid && (!curProj || curProj.uuid !== projectUuid)) {
  await eda.dmt_Project.openProject(projectUuid);
  await eda.dmt_Project.waitForReady(projectUuid, 60000);
}
if (!dutPcbUuid) {
  try {
    const curPcb = await eda.dmt_Pcb.getCurrentPcbInfo();
    if (curPcb && curPcb.uuid) dutPcbUuid = curPcb.uuid;
  } catch (_) {}
}

const existingPcbs = await eda.dmt_Pcb.getAllPcbsInfo();
for (const p of existingPcbs || []) {
  if (p.name === pcbName) {
    if (dutPcbUuid && p.uuid === dutPcbUuid) {
      throw new Error(`REFUSE_DELETE_DUT_PCB: 拒绝删除原 DUT PCB (${pcbName})`);
    }
    await eda.dmt_Pcb.deletePcb(p.uuid);
    await eda.dmt_Project.waitForReady(projectUuid, 60000);
  }
}

const pcbUuid = await eda.dmt_Pcb.createPcb();
await eda.dmt_Project.waitForReady(projectUuid, 60000);
await eda.dmt_Pcb.modifyPcbName(pcbUuid, pcbName);
await eda.dmt_Project.waitForReady(projectUuid, 60000);

const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (tabId) {
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
}

// 写入新板框 (Layer 11)
let outlinePoly = eda.pcb_MathPolygon.createPolygon(ARGS.outlinePolyFlat);
if (!outlinePoly && ARGS.outlineRectMil) {
  const ob = ARGS.outlineRectMil;
  outlinePoly = eda.pcb_MathPolygon.createPolygon(['R', ob.xLeft, ob.yTop, ob.w, ob.h, 0, 0]);
}
if (!outlinePoly) {
  throw new Error('CREATE_OUTLINE_POLYGON_FAILED');
}
await eda.pcb_PrimitivePolyline.create('', 11, outlinePoly, 10, false);

// 写入代表性焊盘与新安装孔以供真实 PCB_Drc 校验
for (const pad of ARGS.padsMil || []) {
  const layer = pad.holeMil > 0 ? 12 : (pad.layerId === 1 ? 1 : 2);
  await eda.pcb_PrimitivePad.create(
    layer,
    pad.padNumber,
    pad.xMil,
    pad.yMil,
    0,
    ['ELLIPSE', pad.wMil, pad.hMil],
    pad.net,
    pad.holeMil > 0 ? ['ROUND', pad.holeMil] : undefined,
    0,
    0,
    0,
    true,
    0
  );
}

for (const mh of ARGS.holesMil || []) {
  await eda.pcb_PrimitivePad.create(
    12,
    mh.id,
    mh.xMil,
    mh.yMil,
    0,
    ['ELLIPSE', mh.diaMil, mh.diaMil],
    '',
    ['ROUND', mh.diaMil],
    0,
    0,
    0,
    false,
    0
  );
}

try { await eda.dmt_Project.saveProject(); } catch (_) {}
await eda.dmt_Project.waitForReady(projectUuid, 60000);

const drcOk = await eda.pcb_Drc.check(true, false, false);
const drcRaw = await eda.pcb_Drc.check(true, false, true);
const drcDetails = Array.isArray(drcRaw) ? drcRaw : [];

return {
  pcb_uuid: pcbUuid,
  pcb_name: pcbName,
  drc_passed: Boolean(drcOk),
  drc_violations: drcDetails.length,
  drc_details: drcDetails.slice(0, 30),
};
"""

_LIVE_SYNC_TARGET_JS = r"""
const targetPcbUuid = ARGS.targetPcbUuid;
const tabId = await eda.dmt_EditorControl.openDocument(targetPcbUuid);
if (tabId) {
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
}

// 必须无参调用 getAll() 再按 layer===11 过滤
const allPolys = await eda.pcb_PrimitivePolyline.getAll();
const oldOutlineIds = [];
for (const pl of allPolys || []) {
  if (typeof pl.getState_Layer === 'function' && pl.getState_Layer() === 11) {
    oldOutlineIds.push(pl.getState_PrimitiveId());
  }
}
if (oldOutlineIds.length > 0) {
  await eda.pcb_PrimitivePolyline.delete(oldOutlineIds);
}

const outlinePoly = eda.pcb_MathPolygon.createPolygon(ARGS.outlinePolyFlat);
await eda.pcb_PrimitivePolyline.create('', 11, outlinePoly, 10, false);

for (const mh of ARGS.addedHolesMil || []) {
  await eda.pcb_PrimitivePad.create(
    12,
    mh.id,
    mh.xMil,
    mh.yMil,
    0,
    ['ELLIPSE', mh.diaMil, mh.diaMil],
    '',
    ['ROUND', mh.diaMil, mh.diaMil],
    0,
    0,
    0,
    false,
    0
  );
}

try { await eda.dmt_Project.saveProject(); } catch (_) {}
const drcOk = await eda.pcb_Drc.check(true, false, false);
const drcRaw = await eda.pcb_Drc.check(true, false, true);
const drcDetails = Array.isArray(drcRaw) ? drcRaw : [];

return {
  pcb_uuid: targetPcbUuid,
  pcb_name: targetPcbUuid,
  drc_passed: Boolean(drcOk),
  drc_violations: drcDetails.length,
  drc_details: drcDetails.slice(0, 30),
};
"""


def prepare_dxf_clone_args(
    updated_ir: DutIR,
    clone_name: str | None = None,
    project_uuid: str | None = None,
) -> dict[str, Any]:
    """构造供嘉立创EDA新建克隆 PCB 消费的 args（SSOT）。"""
    poly_flat: list[Any] = []
    pts = updated_ir.outline.points_mm
    for idx, (px, py) in enumerate(pts):
        if idx > 0:
            poly_flat.append("L")
        poly_flat.extend([round(px * MM_TO_MIL, 3), round(py * MM_TO_MIL, 3)])
    if pts:
        poly_flat.append("L")
        poly_flat.extend([round(pts[0][0] * MM_TO_MIL, 3), round(pts[0][1] * MM_TO_MIL, 3)])

    pcb_name = clone_name or f"SyncRoundtrip_{updated_ir.project_name}"
    pads_mil = [
        {
            "layerId": p.layer_id if p.layer_id in (1, 2, 12) else (12 if p.side == "through" else 2),
            "padNumber": p.pad_number or str(idx + 1),
            "xMil": round(p.x_mm * MM_TO_MIL, 3),
            "yMil": round(p.y_mm * MM_TO_MIL, 3),
            "wMil": round(max(0.2, p.width_mm) * MM_TO_MIL, 3),
            "hMil": round(max(0.2, p.height_mm) * MM_TO_MIL, 3),
            "net": p.net,
            "holeMil": round(p.hole_diameter_mm * MM_TO_MIL, 3) if p.hole_diameter_mm > 0 else 0.0,
        }
        for idx, p in enumerate(updated_ir.pads[:120])
    ]
    holes_mil = [
        {
            "id": mh.id,
            "xMil": round(mh.x_mm * MM_TO_MIL, 3),
            "yMil": round(mh.y_mm * MM_TO_MIL, 3),
            "diaMil": round(mh.diameter_mm * MM_TO_MIL, 3),
        }
        for mh in updated_ir.mounting_holes
    ]
    b0, b1, b2, b3 = updated_ir.outline.bbox_mm
    outline_rect_mil = {
        "xLeft": round(b0 * MM_TO_MIL, 3),
        "yTop": round(b3 * MM_TO_MIL, 3),
        "w": round((b2 - b0) * MM_TO_MIL, 3),
        "h": round((b3 - b1) * MM_TO_MIL, 3),
    }
    return {
        "projectUuid": project_uuid if project_uuid is not None else updated_ir.project_uuid,
        "dutPcbUuid": updated_ir.pcb_uuid,
        "pcbName": pcb_name,
        "outlinePolyFlat": poly_flat,
        "outlineRectMil": outline_rect_mil,
        "padsMil": pads_mil,
        "holesMil": holes_mil,
    }


def sync_dxf_to_lceda(
    client: LcedaClient | None,
    session_id: str | None,
    dut_ir: DutIR,
    dxf_path: str | Path,
    output_dir: str | Path,
    clone_name: str | None = None,
    target_pcb_uuid: str | None = None,
    regenerate_3d: bool = True,
    params: JigParams | None = None,
) -> DxfSyncResult:
    """执行 DXF 反向同步：更新 DutIR、校验净距、可选回写 lceda-pro PCB 并重生成 3D 治具。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    updated_ir, diff = apply_dxf_to_ir(dut_ir, dxf_path)
    ir_path = out_dir / "updated_dut_ir.json"
    ir_path.write_text(updated_ir.model_dump_json(indent=2), encoding="utf-8")

    live_pcb_uuid: str | None = None
    live_pcb_name: str | None = None
    drc_passed: bool | None = None
    drc_violations: int | None = None
    drc_details: list[Any] = []

    if client is not None and session_id is not None:
        clone_args = prepare_dxf_clone_args(updated_ir, clone_name=clone_name, project_uuid=dut_ir.project_uuid)

        if target_pcb_uuid and not clone_name:
            added_holes = [
                {
                    "id": hc.hole_id,
                    "xMil": round(hc.new_xy_mm[0] * MM_TO_MIL, 3),
                    "yMil": round(hc.new_xy_mm[1] * MM_TO_MIL, 3),
                    "diaMil": round(hc.diameter_mm * MM_TO_MIL, 3),
                }
                for hc in diff.hole_changes
                if hc.kind in ("added", "moved") and hc.new_xy_mm is not None
            ]
            res = client.invoke(
                session_id,
                _LIVE_SYNC_TARGET_JS,
                args={
                    "targetPcbUuid": target_pcb_uuid,
                    "outlinePolyFlat": clone_args["outlinePolyFlat"],
                    "addedHolesMil": added_holes,
                },
                timeout_ms=60000,
            )
        else:
            res = client.invoke(
                session_id,
                _LIVE_SYNC_CLONE_JS,
                args=clone_args,
                timeout_ms=90000,
            )
        if isinstance(res, dict):
            live_pcb_uuid = res.get("pcb_uuid")
            live_pcb_name = res.get("pcb_name")
            drc_passed = res.get("drc_passed")
            drc_violations = res.get("drc_violations")
            drc_details = list(res.get("drc_details") or [])

    regen_dir: str | None = None
    if regenerate_3d:
        cad_dir = out_dir / "cad_updated"
        new_plan = plan_probes(updated_ir, allow_downgrade=True)
        (out_dir / "updated_probe_plan.json").write_text(new_plan.model_dump_json(indent=2), encoding="utf-8")
        p = params or JigParams()
        cad_res = export_cad_outputs(updated_ir, new_plan, cad_dir, p)
        intf = check_interference(
            updated_ir,
            new_plan,
            cad_res,
            params=p,
            render_png_path=cad_dir / "preview_views.png",
        )
        export_solidworks_bundle(updated_ir, new_plan, cad_res, cad_dir, p)
        (cad_dir / "interference_report.json").write_text(intf.model_dump_json(indent=2), encoding="utf-8")
        regen_dir = str(cad_dir)

    ok = len(diff.clearance_violations) == 0 and (drc_passed is not False)
    result = DxfSyncResult(
        ok=ok,
        diff=diff,
        updated_ir_path=str(ir_path),
        live_pcb_uuid=live_pcb_uuid,
        live_pcb_name=live_pcb_name,
        drc_passed=drc_passed,
        drc_violations=drc_violations,
        drc_details=drc_details,
        regenerated_cad_dir=regen_dir,
    )
    (out_dir / "dxf_sync_result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result
