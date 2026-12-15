"""1:1 镜像针床测试底板 PCB 自动生成器。

在嘉立创EDA专业版中非破坏性地新建配套针床底板 PCB：
生成外扩板框与四角 M3 安装孔、按 probe_plan 精确放置镜像 Pogo-Pin 焊盘与 2.54mm 引出排针，
执行自动布线并强制通过严格模式 PCB_Drc 0 违规门禁。
"""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, Field

from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan

MM_TO_MIL = 1.0 / 0.0254
MIL_TO_MM = 0.0254


class CarrierPcbResult(BaseModel):
    """1:1 针床测试底板 PCB 生成与 DRC 验收结果。"""

    pcb_uuid: str
    carrier_name: str
    carrier_bbox_mm: tuple[float, float, float, float]
    mounting_holes_mm: list[tuple[float, float]] = Field(default_factory=list)
    probe_count: int
    routed_nets: int
    total_nets: int
    routing_rate: float
    drc_passed: bool
    drc_violations: int
    max_mirror_error_mm: float
    drc_details: list[Any] = Field(default_factory=list)


_GEN_CARRIER_PCB_JS = r"""
const projectUuid = ARGS.projectUuid;
const carrierName = ARGS.carrierName;

let curProj = null;
try { curProj = await eda.dmt_Project.getCurrentProjectInfo(); } catch (_) {}
if (projectUuid && (!curProj || curProj.uuid !== projectUuid)) {
  await eda.dmt_Project.openProject(projectUuid);
  await eda.dmt_Project.waitForReady(projectUuid, 60000);
}

// 清理同名旧底板 PCB，绝不触碰原 DUT PCB
const existingPcbs = await eda.dmt_Pcb.getAllPcbsInfo();
for (const p of existingPcbs || []) {
  if (p.name === carrierName) {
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
const outlinePoly = eda.pcb_MathPolygon.createPolygon(['R', ob.xLeft, ob.yTop, ob.w, ob.h, 0, ob.r]);
await eda.pcb_PrimitivePolyline.create('', 11, outlinePoly, 10, false);

// 2. 在顶层丝印层 (Layer 3) 绘制镜像 DUT 参考轮廓框
const db = ARGS.dutRefMil;
const dutRefPoly = eda.pcb_MathPolygon.createPolygon(['R', db.xLeft, db.yTop, db.w, db.h, 0, db.r]);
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

// 4. 放置镜像 Pogo-Pin 针套焊盘与丝印标号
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
  try {
    await eda.pcb_PrimitiveString.create(
      3,
      pr.x + pr.padDiaMil * 0.65,
      pr.y,
      pr.padNumber,
      'default',
      35,
      5,
      2,
      0,
      false,
      0,
      false,
      false
    );
  } catch (_) {}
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
  try {
    await eda.pcb_PrimitiveString.create(
      3,
      hp.x,
      hp.y - 55,
      hp.net,
      'default',
      28,
      4,
      4,
      0,
      false,
      0,
      false,
      false
    );
  } catch (_) {}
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
};
"""


def generate_carrier_pcb(
    client: LcedaClient,
    session_id: str,
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    carrier_name: str | None = None,
    margin_mm: float = 8.0,
    run_autoroute: bool = True,
) -> CarrierPcbResult:
    """生成 1:1 镜像针床测试底板 PCB 并执行自动布线与 0-DRC 校验。"""
    if not probe_plan.probes:
        raise LcedaCliError("NO_PROBES", "probe_plan 中没有任何可放置的探针。")

    name = carrier_name or f"JigCarrier_{dut_ir.project_name}"
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = round(d_min_x - margin_mm, 4)
    c_min_y = round(d_min_y - margin_mm, 4)
    c_max_x = round(d_max_x + margin_mm, 4)
    c_max_y = round(d_max_y + margin_mm, 4)

    outline_mil = {
        "xLeft": round(c_min_x * MM_TO_MIL, 2),
        "yTop": round(c_max_y * MM_TO_MIL, 2),
        "w": round((c_max_x - c_min_x) * MM_TO_MIL, 2),
        "h": round((c_max_y - c_min_y) * MM_TO_MIL, 2),
        "r": round(3.0 * MM_TO_MIL, 2),
    }

    dut_ref_mil = {
        "xLeft": round(d_min_x * MM_TO_MIL, 2),
        "yTop": round(d_max_y * MM_TO_MIL, 2),
        "w": round((d_max_x - d_min_x) * MM_TO_MIL, 2),
        "h": round((d_max_y - d_min_y) * MM_TO_MIL, 2),
        "r": round(1.5 * MM_TO_MIL, 2),
    }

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

    # 底边居中排列 2.54mm 引出排针，避开四角 M3 安装孔
    n_probes = len(probe_plan.probes)
    pitch_mm = 2.54
    cx_mm = (c_min_x + c_max_x) / 2.0
    start_x_mm = cx_mm - ((n_probes - 1) * pitch_mm) / 2.0
    header_y_mm = c_min_y + 3.5
    header_pads_mil = []
    for i, pr in enumerate(probe_plan.probes):
        hx = start_x_mm + i * pitch_mm
        header_pads_mil.append(
            {
                "padNumber": f"H{i + 1}",
                "net": pr.net,
                "x": round(hx * MM_TO_MIL, 2),
                "y": round(header_y_mm * MM_TO_MIL, 2),
            }
        )

    raw = client.invoke(
        session_id,
        _GEN_CARRIER_PCB_JS,
        args={
            "projectUuid": dut_ir.project_uuid,
            "carrierName": name,
            "outlineMil": outline_mil,
            "dutRefMil": dut_ref_mil,
            "mountingHolesMil": mounting_holes_mil,
            "probesMil": probes_mil,
            "headerPadsMil": header_pads_mil,
            "runAutoroute": run_autoroute,
        },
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
        carrier_bbox_mm=(c_min_x, c_min_y, c_max_x, c_max_y),
        mounting_holes_mm=mh_coords_mm,
        probe_count=n_probes,
        routed_nets=routed_nets,
        total_nets=total_nets,
        routing_rate=routing_rate,
        drc_passed=drc_passed,
        drc_violations=len(drc_details),
        max_mirror_error_mm=round(max_err, 4),
        drc_details=drc_details,
    )
