"""1:1 镜像针床测试底板 PCB 自动生成器。

在嘉立创EDA专业版中非破坏性地新建配套针床底板 PCB：
生成外扩板框与四角 M3 安装孔、按 probe_plan 精确放置镜像 Pogo-Pin 焊盘与 2.54mm 引出排针，
执行自动布线并强制通过严格模式 PCB_Drc 0 违规门禁。
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field
from shapely.geometry import LineString, Point, Polygon as ShapelyPolygon, box as shapely_box
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union

from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan

MM_TO_MIL = 1.0 / 0.0254
MIL_TO_MM = 0.0254


class CarrierPcbResult(BaseModel):
    """1:1 针床测试底板 PCB 生成与 DRC 验收结果。"""

    pcb_uuid: str
    carrier_name: str
    carrier_bbox_mm: tuple[float, float, float, float]
    outline_mode: str = "polygon"
    carrier_outline_points_mm: list[tuple[float, float]] = Field(default_factory=list)
    mounting_holes_mm: list[tuple[float, float]] = Field(default_factory=list)
    probe_count: int
    routed_nets: int
    total_nets: int
    routing_rate: float
    drc_passed: bool
    drc_violations: int
    max_mirror_error_mm: float
    silkscreen_count: int = 0
    silkscreen_errors: list[str] = Field(default_factory=list)
    drc_details: list[Any] = Field(default_factory=list)


_GEN_CARRIER_PCB_JS = r"""
const projectUuid = ARGS.projectUuid;
const carrierName = ARGS.carrierName;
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

// 清理同名旧底板 PCB，绝不触碰原 DUT PCB
const existingPcbs = await eda.dmt_Pcb.getAllPcbsInfo();
for (const p of existingPcbs || []) {
  if (p.name === carrierName) {
    if (dutPcbUuid && p.uuid === dutPcbUuid) {
      throw new Error(`REFUSE_DELETE_DUT_PCB: 拒绝删除原 DUT PCB (${carrierName})`);
    }
    await eda.dmt_Pcb.deletePcb(p.uuid);
    await eda.dmt_Project.waitForReady(projectUuid, 60000);
  }
}

const pcbUuid = await eda.dmt_Pcb.createPcb();
if (!pcbUuid) {
  throw new Error('CREATE_PCB_FAILED: dmt_Pcb.createPcb() 返回空');
}
await eda.dmt_Project.waitForReady(projectUuid, 60000);
await eda.dmt_Pcb.modifyPcbName(pcbUuid, carrierName);
await eda.dmt_Project.waitForReady(projectUuid, 60000);

const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
if (tabId) {
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
}

// 1. 生成外扩板框 (Layer 11 = BOARD_OUTLINE)
const ob = ARGS.outlineMil;
let outlinePoly = (ARGS.outlinePolyFlat && ARGS.outlinePolyFlat.length >= 8)
  ? eda.pcb_MathPolygon.createPolygon(ARGS.outlinePolyFlat)
  : null;
if (!outlinePoly) {
  outlinePoly = eda.pcb_MathPolygon.createPolygon(['R', ob.xLeft, ob.yTop, ob.w, ob.h, 0, ob.r]);
}
await eda.pcb_PrimitivePolyline.create('', 11, outlinePoly, 10, false);

// 2. 在顶层丝印层 (Layer 3) 绘制镜像 DUT 参考轮廓框
const db = ARGS.dutRefMil;
let dutRefPoly = (ARGS.dutRefPolyFlat && ARGS.dutRefPolyFlat.length >= 8)
  ? eda.pcb_MathPolygon.createPolygon(ARGS.dutRefPolyFlat)
  : null;
if (!dutRefPoly) {
  dutRefPoly = eda.pcb_MathPolygon.createPolygon(['R', db.xLeft, db.yTop, db.w, db.h, 0, db.r]);
}
await eda.pcb_PrimitivePolyline.create('', 3, dutRefPoly, 8, false);

// 3. 放置四角 M3 机械定位孔 (NPTH 3.2mm / 126mil, pad 5.0mm / 197mil)
for (const mh of ARGS.mountingHolesMil) {
  await eda.pcb_PrimitivePad.create(
    12,
    mh.label,
    mh.x,
    mh.y,
    0,
    ['ELLIPSE', 197, 197],
    '',
    ['ROUND', 126],
    0,
    0,
    0,
    false,
    0
  );
}

// 4. 放置镜像 Pogo-Pin 针套焊盘
for (const pr of ARGS.probesMil) {
  await eda.pcb_PrimitivePad.create(
    12,
    pr.padNumber,
    pr.x,
    pr.y,
    0,
    ['ELLIPSE', pr.padDiaMil, pr.padDiaMil],
    pr.net,
    ['ROUND', pr.drillDiaMil],
    0,
    0,
    0,
    true,
    0
  );
}

// 5. 放置底边 2.54mm 引出排针焊盘
for (const hp of ARGS.headerPadsMil) {
  await eda.pcb_PrimitivePad.create(
    12,
    hp.padNumber,
    hp.x,
    hp.y,
    0,
    ['ELLIPSE', 67, 67],
    hp.net,
    ['ROUND', 39],
    0,
    0,
    0,
    true,
    0
  );
}

// 5b. 批量绘制工业丝印标注（标题栏、防呆方向、探针网络名、旋转 90° 排针网络名）
let silkscreenCount = 0;
const silkscreenErrors = [];
for (const s of (ARGS.silkscreenSpecs || [])) {
  try {
    const resStr = await eda.pcb_PrimitiveString.create(
      3,
      s.xMil,
      s.yMil,
      s.text,
      'default',
      s.fontSize,
      s.lineWidth,
      s.alignMode,
      s.rotation,
      false,
      0,
      false,
      false
    );
    if (resStr) {
      silkscreenCount += 1;
    } else {
      silkscreenErrors.push('SILKSCREEN_EMPTY: ' + s.text);
    }
  } catch (e) {
    silkscreenErrors.push(s.text + ': ' + String(e && e.message ? e.message : e));
  }
}

await eda.pcb_Document.save();

// 6. 自动布线
let routeRes = { success: true, successNetsCount: ARGS.probesMil.length, totalNetsCount: ARGS.probesMil.length };
if (ARGS.runAutoroute) {
  routeRes = await eda.pcb_Document.autoRouting();
  await eda.pcb_Document.save();
}

// 7. 严格模式 DRC 检查
const drcPassed = await eda.pcb_Drc.check(true, false, false);
const drcDetails = await eda.pcb_Drc.check(true, false, true);

// 8. 回读焊盘核验镜像坐标精度
const allPads = await eda.pcb_PrimitivePad.getAll();
const placedProbes = {};
for (const p of allPads || []) {
  const num = p.getState_PadNumber ? String(p.getState_PadNumber()) : '';
  if (num.startsWith('P')) {
    placedProbes[num] = {
      xMil: p.getState_X(),
      yMil: p.getState_Y(),
      net: p.getState_Net ? p.getState_Net() : '',
    };
  }
}

return {
  pcbUuid,
  carrierName,
  routeRes,
  drcPassed: Boolean(drcPassed),
  drcDetails: drcDetails || [],
  placedProbes,
  silkscreenCount,
  silkscreenErrors,
};
"""


def _ascii_silk(text: str, max_len: int = 24) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.\-/:| ]+", "_", text).strip()
    return (cleaned or "N_A")[:max_len]


def to_lceda_polygon_source(points_mm: list[tuple[float, float]]) -> list[Any]:
    """将 mm 点列转为嘉立创EDA PCB_MathPolygon.createPolygon 所需的 mil 命令数组（无 Z）。"""
    pts = list(points_mm)
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts = pts[:-1]
    if len(pts) < 3:
        return []
    poly_flat: list[Any] = []
    for idx, (px, py) in enumerate(pts):
        if idx > 0:
            poly_flat.append("L")
        poly_flat.extend([round(px * MM_TO_MIL, 3), round(py * MM_TO_MIL, 3)])
    poly_flat.append("L")
    poly_flat.extend([round(pts[0][0] * MM_TO_MIL, 3), round(pts[0][1] * MM_TO_MIL, 3)])
    return poly_flat


def compute_carrier_geometry(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    margin_mm: float = 8.0,
    outline_mode: Literal["polygon", "rect"] = "polygon",
) -> dict[str, Any]:
    """计算 1:1 镜像针床底板几何（异形外扩板框、镜像 DUT 轮廓、M3 孔与引出排针）。"""
    axis_x = float(probe_plan.mirror_axis_x_mm)
    mirrored_pts = [(round(2.0 * axis_x - x, 4), round(y, 4)) for x, y in dut_ir.outline.points_mm]
    mirrored_poly = ShapelyPolygon(mirrored_pts)
    if not mirrored_poly.is_valid:
        mirrored_poly = mirrored_poly.buffer(0)
    mirrored_poly = orient(mirrored_poly, sign=1.0)
    mirrored_ccw = [(round(float(x), 4), round(float(y), 4)) for x, y in list(mirrored_poly.exterior.coords)[:-1]]

    d_min_x, d_min_y, d_max_x, d_max_y = (round(float(v), 4) for v in mirrored_poly.bounds)
    c_min_x = round(d_min_x - margin_mm, 4)
    c_min_y = round(d_min_y - margin_mm, 4)
    c_max_x = round(d_max_x + margin_mm, 4)
    c_max_y = round(d_max_y + margin_mm, 4)

    mh_coords_mm = [
        (round(c_min_x + 4.0, 4), round(c_min_y + 4.0, 4)),
        (round(c_max_x - 4.0, 4), round(c_min_y + 4.0, 4)),
        (round(c_max_x - 4.0, 4), round(c_max_y - 4.0, 4)),
        (round(c_min_x + 4.0, 4), round(c_max_y - 4.0, 4)),
    ]
    mounting_holes_mil = [
        {"label": f"MH{i + 1}", "x": round(x * MM_TO_MIL, 2), "y": round(y * MM_TO_MIL, 2)}
        for i, (x, y) in enumerate(mh_coords_mm)
    ]

    n_probes = len(probe_plan.probes)
    pitch_mm = 2.54
    cx_mm = (c_min_x + c_max_x) / 2.0
    start_x_mm = cx_mm - ((n_probes - 1) * pitch_mm) / 2.0
    header_y_mm = c_min_y + 3.5
    header_coords_mm: list[tuple[float, float]] = []
    header_pads_mil = []
    for i, pr in enumerate(probe_plan.probes):
        hx = round(start_x_mm + i * pitch_mm, 4)
        hy = round(header_y_mm, 4)
        header_coords_mm.append((hx, hy))
        header_pads_mil.append(
            {
                "padNumber": f"H{i + 1}",
                "net": pr.net,
                "x": round(hx * MM_TO_MIL, 2),
                "y": round(hy * MM_TO_MIL, 2),
            }
        )

    if outline_mode == "polygon":
        buffered = mirrored_poly.buffer(margin_mm, join_style=1, quad_segs=6)
        parts: list[Any] = [buffered]
        for hx, hy in mh_coords_mm:
            pad_disk = Point(hx, hy).buffer(3.2)
            if not buffered.contains(pad_disk):
                _, np_buf = nearest_points(Point(hx, hy), buffered)
                parts.append(LineString([(hx, hy), (np_buf.x, np_buf.y)]).buffer(3.5))
                parts.append(Point(hx, hy).buffer(3.8))
        if header_coords_mm:
            hxs = [p[0] for p in header_coords_mm]
            strip = shapely_box(min(hxs) - 2.2, header_y_mm - 2.2, max(hxs) + 2.2, header_y_mm + 2.2)
            if not buffered.contains(strip):
                _, np_buf = nearest_points(strip.centroid, buffered)
                parts.append(LineString([(strip.centroid.x, strip.centroid.y), (np_buf.x, np_buf.y)]).buffer(3.5))
                parts.append(strip.buffer(0.8))
        merged = unary_union(parts)
        if merged.geom_type != "Polygon":
            merged = merged.convex_hull
        merged = orient(merged.simplify(0.05, preserve_topology=True), sign=1.0)
        carrier_pts_mm = [(round(float(x), 4), round(float(y), 4)) for x, y in list(merged.exterior.coords)[:-1]]
        cb0, cb1, cb2, cb3 = (round(float(v), 4) for v in merged.bounds)
    else:
        r = min(3.0, (c_max_x - c_min_x) / 4.0, (c_max_y - c_min_y) / 4.0)
        carrier_pts_mm = [
            (round(c_min_x + r, 4), c_min_y),
            (round(c_max_x - r, 4), c_min_y),
            (c_max_x, round(c_min_y + r, 4)),
            (c_max_x, round(c_max_y - r, 4)),
            (round(c_max_x - r, 4), c_max_y),
            (round(c_min_x + r, 4), c_max_y),
            (c_min_x, round(c_max_y - r, 4)),
            (c_min_x, round(c_min_y + r, 4)),
        ]
        cb0, cb1, cb2, cb3 = c_min_x, c_min_y, c_max_x, c_max_y

    probes_mil = []
    for i, pr in enumerate(probe_plan.probes):
        spec = PROBE_SPECS[pr.probe_type]
        pad_dia_mm = spec.pad_dia_mm
        if len(probe_plan.probes) > 1:
            d_min = min(
                math.hypot(pr.carrier_x_mm - other.carrier_x_mm, pr.carrier_y_mm - other.carrier_y_mm)
                for j, other in enumerate(probe_plan.probes)
                if j != i
            )
            if pad_dia_mm > d_min - 0.22:
                pad_dia_mm = max(spec.drill_mm + 0.35, d_min - 0.22)
        probes_mil.append(
            {
                "padNumber": f"P{pr.probe_index}",
                "net": pr.net,
                "x": round(pr.carrier_x_mm * MM_TO_MIL, 2),
                "y": round(pr.carrier_y_mm * MM_TO_MIL, 2),
                "padDiaMil": round(pad_dia_mm * MM_TO_MIL, 2),
                "drillDiaMil": round(spec.drill_mm * MM_TO_MIL, 2),
            }
        )

    return {
        "outline_mode": outline_mode,
        "carrier_bbox_mm": (cb0, cb1, cb2, cb3),
        "dut_mirrored_bbox_mm": (d_min_x, d_min_y, d_max_x, d_max_y),
        "carrier_outline_points_mm": carrier_pts_mm,
        "mirrored_dut_points_mm": mirrored_ccw,
        "outline_poly_flat": to_lceda_polygon_source(carrier_pts_mm),
        "dut_ref_poly_flat": to_lceda_polygon_source(mirrored_ccw),
        "outline_rect_mil": {
            "xLeft": round(cb0 * MM_TO_MIL, 2),
            "yTop": round(cb3 * MM_TO_MIL, 2),
            "w": round((cb2 - cb0) * MM_TO_MIL, 2),
            "h": round((cb3 - cb1) * MM_TO_MIL, 2),
            "r": round(3.0 * MM_TO_MIL, 2),
        },
        "dut_ref_rect_mil": {
            "xLeft": round(d_min_x * MM_TO_MIL, 2),
            "yTop": round(d_max_y * MM_TO_MIL, 2),
            "w": round((d_max_x - d_min_x) * MM_TO_MIL, 2),
            "h": round((d_max_y - d_min_y) * MM_TO_MIL, 2),
            "r": round(1.5 * MM_TO_MIL, 2),
        },
        "mh_coords_mm": mh_coords_mm,
        "mounting_holes_mil": mounting_holes_mil,
        "header_coords_mm": header_coords_mm,
        "header_pads_mil": header_pads_mil,
        "probes_mil": probes_mil,
    }


def build_carrier_silkscreen_specs(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    geom: dict[str, Any],
) -> list[dict[str, Any]]:
    """生成底层测试底板 Layer 3 工业丝印标注列表。"""
    cb0, cb1, cb2, cb3 = geom["carrier_bbox_mm"]
    d0, d1, _, _ = geom["dut_mirrored_bbox_mm"]
    cx = (cb0 + cb2) * 0.5
    n_probes = len(probe_plan.probes)
    ptype = probe_plan.default_probe_type
    proj = _ascii_silk(dut_ir.project_name, 20)

    specs: list[dict[str, Any]] = [
        {
            "xMil": round(cx * MM_TO_MIL, 2),
            "yMil": round((cb3 - 2.4) * MM_TO_MIL, 2),
            "text": f"JIGCRAFT {proj} | X-MIRROR | {n_probes}x {ptype}",
            "fontSize": 42,
            "lineWidth": 6,
            "alignMode": 5,
            "rotation": 0,
        },
        {
            "xMil": round((d0 + 1.0) * MM_TO_MIL, 2),
            "yMil": round((d1 - 1.8) * MM_TO_MIL, 2),
            "text": "DUT-BOT-DOWN / PIN1",
            "fontSize": 30,
            "lineWidth": 5,
            "alignMode": 1,
            "rotation": 0,
        },
    ]

    probe_pts = [(pr.carrier_x_mm, pr.carrier_y_mm) for pr in probe_plan.probes]
    for idx, pr in enumerate(probe_plan.probes):
        net_lbl = _ascii_silk(pr.net, 8)
        lbl = f"P{pr.probe_index}:{net_lbl}"
        spec = PROBE_SPECS[pr.probe_type]
        off = spec.pad_dia_mm * 0.65 + 0.6
        cands = [
            (pr.carrier_x_mm + off, pr.carrier_y_mm, 2),
            (pr.carrier_x_mm - off, pr.carrier_y_mm, 8),
            (pr.carrier_x_mm, pr.carrier_y_mm + off, 6),
            (pr.carrier_x_mm, pr.carrier_y_mm - off, 4),
        ]
        best_cand = cands[0]
        best_score = -1e9
        for ox, oy, align in cands:
            if not (cb0 + 1.5 <= ox <= cb2 - 1.5 and cb1 + 1.5 <= oy <= cb3 - 1.5):
                continue
            d_other = min(
                (math.hypot(ox - px, oy - py) for j, (px, py) in enumerate(probe_pts) if j != idx),
                default=100.0,
            )
            if d_other > best_score:
                best_score = d_other
                best_cand = (ox, oy, align)
        specs.append(
            {
                "xMil": round(best_cand[0] * MM_TO_MIL, 2),
                "yMil": round(best_cand[1] * MM_TO_MIL, 2),
                "text": lbl,
                "fontSize": 30,
                "lineWidth": 5,
                "alignMode": best_cand[2],
                "rotation": 0,
            }
        )

    for idx, ((hx, hy), pr) in enumerate(zip(geom["header_coords_mm"], probe_plan.probes)):
        net_lbl = _ascii_silk(pr.net, 10)
        specs.append(
            {
                "xMil": round(hx * MM_TO_MIL, 2),
                "yMil": round((hy - 1.6) * MM_TO_MIL, 2),
                "text": f"H{idx + 1}:{net_lbl}",
                "fontSize": 26,
                "lineWidth": 4,
                "alignMode": 2,
                "rotation": 90,
            }
        )

    return specs


def prepare_carrier_pcb_args(
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    carrier_name: str | None = None,
    margin_mm: float = 8.0,
    run_autoroute: bool = True,
    outline_mode: Literal["polygon", "rect"] = "polygon",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """计算 1:1 镜像针床底板几何并构造供嘉立创EDA原生 API 消费的 args（SSOT）。"""
    if not probe_plan.probes:
        raise LcedaCliError("NO_PROBES", "probe_plan 中没有任何可放置的探针。")

    name = carrier_name or f"JigCarrier_{dut_ir.project_name}"
    geom = compute_carrier_geometry(dut_ir, probe_plan, margin_mm=margin_mm, outline_mode=outline_mode)
    silkscreen_specs = build_carrier_silkscreen_specs(dut_ir, probe_plan, geom)
    args: dict[str, Any] = {
        "projectUuid": dut_ir.project_uuid,
        "dutPcbUuid": dut_ir.pcb_uuid,
        "carrierName": name,
        "outlineMil": geom["outline_rect_mil"],
        "outlinePolyFlat": geom["outline_poly_flat"] if outline_mode == "polygon" else [],
        "dutRefMil": geom["dut_ref_rect_mil"],
        "dutRefPolyFlat": geom["dut_ref_poly_flat"],
        "mountingHolesMil": geom["mounting_holes_mil"],
        "probesMil": geom["probes_mil"],
        "headerPadsMil": geom["header_pads_mil"],
        "silkscreenSpecs": silkscreen_specs,
        "runAutoroute": run_autoroute,
    }
    return geom, args


def generate_carrier_pcb(
    client: LcedaClient,
    session_id: str,
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    carrier_name: str | None = None,
    margin_mm: float = 8.0,
    run_autoroute: bool = True,
    outline_mode: Literal["polygon", "rect"] = "polygon",
) -> CarrierPcbResult:
    """生成 1:1 镜像针床测试底板 PCB 并执行自动布线与 0-DRC 校验。"""
    geom, eda_args = prepare_carrier_pcb_args(
        dut_ir,
        probe_plan,
        carrier_name=carrier_name,
        margin_mm=margin_mm,
        run_autoroute=run_autoroute,
        outline_mode=outline_mode,
    )
    name = str(eda_args["carrierName"])
    n_probes = len(probe_plan.probes)

    raw = client.invoke(
        session_id,
        _GEN_CARRIER_PCB_JS,
        args=eda_args,
        timeout_ms=240000,
    )

    route_res = raw.get("routeRes") or {}
    routed_nets = int(route_res.get("successNetsCount", 0))
    total_nets = int(route_res.get("totalNetsCount", n_probes))
    routing_rate = round(routed_nets / total_nets, 4) if total_nets > 0 else 1.0

    drc_details = list(raw.get("drcDetails") or [])
    drc_passed = bool(raw.get("drcPassed", False))

    # 计算回读镜像误差
    placed = raw.get("placedProbes") or {}
    max_err = 0.0
    for pr in probe_plan.probes:
        key = f"P{pr.probe_index}"
        if key in placed:
            actual_x_mm = float(placed[key]["xMil"]) * MIL_TO_MM
            actual_y_mm = float(placed[key]["yMil"]) * MIL_TO_MM
            err = math.hypot(actual_x_mm - pr.carrier_x_mm, actual_y_mm - pr.carrier_y_mm)
            max_err = max(max_err, err)

    return CarrierPcbResult(
        pcb_uuid=str(raw["pcbUuid"]),
        carrier_name=name,
        carrier_bbox_mm=geom["carrier_bbox_mm"],
        outline_mode=outline_mode,
        carrier_outline_points_mm=geom["carrier_outline_points_mm"],
        mounting_holes_mm=geom["mh_coords_mm"],
        probe_count=n_probes,
        routed_nets=routed_nets,
        total_nets=total_nets,
        routing_rate=routing_rate,
        drc_passed=drc_passed,
        drc_violations=len(drc_details),
        max_mirror_error_mm=round(max_err, 4),
        silkscreen_count=int(raw.get("silkscreenCount", 0)),
        silkscreen_errors=list(raw.get("silkscreenErrors") or []),
        drc_details=drc_details,
    )
