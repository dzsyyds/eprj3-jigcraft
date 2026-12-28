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

// 6b. 可选底层 GND 实心铺铜 (v0.8.0)
let pourWarning = null;
let pourCreated = false;
if (ARGS.enableGndPour && ARGS.hasGndNet && ARGS.pourPolygonSource) {
  try {
    const pourPoly = eda.pcb_MathPolygon.createPolygon(ARGS.pourPolygonSource);
    const pour = await eda.pcb_PrimitivePour.create(
      'GND', 2, pourPoly, 'solid', false, 'JIGCRAFT_GND_POUR', 0, 10, false
    );
    if (pour && typeof pour.rebuildCopperRegion === 'function') {
      await pour.rebuildCopperRegion();
    }
    pourCreated = true;
    await eda.pcb_Document.save();
  } catch (e) {
    pourWarning = String(e && e.message ? e.message : e);
  }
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
  pourCreated,
  pourWarning,
  drcPassed: Boolean(drcPassed),
  drcDetails: drcDetails || [],
  placedProbes,
  silkscreenCount,
  silkscreenErrors,
};
"""

BreakoutTemplate = Literal["header_254", "xh_254", "typec_debug", "bnc_banana"]

_POWER_NET_RE = re.compile(r"(?:^|[_\-/])(VCC|VDD|VBUS|VBAT|VIN|PWR|GND|AGND|DGND|5V|3V3|3\.3V|1V8|12V|24V)(?:$|[_\-/0-9])", re.I)
_DEBUG_NET_RE = re.compile(r"SWD|SWCLK|SWDIO|JTAG|NRST|RST|UART|TXD?|RXD?|BOOT", re.I)
_DIFF_SUFFIX_PAIRS: list[tuple[re.Pattern[str], re.Pattern[str]]] = [
    (re.compile(r"^(.*USB[_-]?)DP$", re.I), re.compile(r"^(.*USB[_-]?)DM$", re.I)),
    (re.compile(r"^(.*CAN[_-]?)H$", re.I), re.compile(r"^(.*CAN[_-]?)L$", re.I)),
    (re.compile(r"^(.*)(D\+)$", re.I), re.compile(r"^(.*)(D-)$", re.I)),
    (re.compile(r"^(.*)(TX\+|RX\+)$", re.I), re.compile(r"^(.*)(TX-|RX-)$", re.I)),
    (re.compile(r"^(.*[_-])P$", re.I), re.compile(r"^(.*[_-])N$", re.I)),
]


def classify_carrier_net(net_name: str) -> Literal["power", "diff", "debug", "signal"]:
    """对载板测试网络分类（用于线宽分层与接插件分组）。"""
    n = (net_name or "").strip()
    if not n:
        return "signal"
    if _POWER_NET_RE.search(n):
        return "power"
    for pos_re, neg_re in _DIFF_SUFFIX_PAIRS:
        if pos_re.match(n) or neg_re.match(n):
            return "diff"
    if _DEBUG_NET_RE.search(n):
        return "debug"
    return "signal"


def pair_differential_nets(nets: list[str]) -> list[tuple[str, str]]:
    """识别并配对差分信号网络（如 USB_DP/USB_DM、CAN_H/CAN_L）。"""
    pairs: list[tuple[str, str]] = []
    used: set[str] = set()
    for a in nets:
        if a in used:
            continue
        for pos_re, neg_re in _DIFF_SUFFIX_PAIRS:
            m = pos_re.match(a)
            if not m:
                continue
            prefix = m.group(1).upper()
            for b in nets:
                if b == a or b in used:
                    continue
                mb = neg_re.match(b)
                if mb and mb.group(1).upper() == prefix:
                    pairs.append((a, b))
                    used.add(a)
                    used.add(b)
                    break
            break
    return pairs


def _order_probes_for_breakout(probes: list[Any]) -> tuple[list[Any], set[str]]:
    """按 电源 -> 差分对（邻脚）-> 调试 -> 普通 IO 排序探针。"""
    diff_pairs = pair_differential_nets([p.net for p in probes])
    diff_map: dict[str, int] = {}
    diff_nets: set[str] = set()
    for idx, (pa, pb) in enumerate(diff_pairs):
        diff_map[pa] = idx * 2
        diff_map[pb] = idx * 2 + 1
        diff_nets.add(pa)
        diff_nets.add(pb)

    def _key(pr: Any) -> tuple[int, int, str]:
        cat = classify_carrier_net(pr.net)
        if pr.net in diff_map:
            return (1, diff_map[pr.net], pr.net)
        if cat == "power":
            return (0, 0 if "GND" in pr.net.upper() else 1, pr.net)
        if cat == "debug":
            return (2, 0, pr.net)
        return (3, 0, pr.net)

    return sorted(probes, key=_key), diff_nets


_BREAKOUT_TEMPLATES: dict[str, dict[str, Any]] = {
    "header_254": {"label": "2.54mm 排针/排母", "pitch_mm": 2.54, "pad_mm": 1.70, "drill_mm": 1.00},
    "xh_254": {"label": "XH2.54 防呆端子", "pitch_mm": 2.54, "pad_mm": 1.80, "drill_mm": 1.05},
    "typec_debug": {"label": "Type-C 供电/调试口", "pitch_mm": 2.00, "pad_mm": 1.50, "drill_mm": 0.85},
    "bnc_banana": {"label": "BNC/4mm 香蕉大电流柱", "pitch_mm": 2.54, "pad_mm": 1.70, "drill_mm": 1.00, "post_pitch_mm": 19.05},
}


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
    breakout_template: BreakoutTemplate = "header_254",
) -> dict[str, Any]:
    """计算 1:1 镜像针床底板几何（异形外扩板框、分层线宽、差分邻脚、4 种引出模板与 GND 铺铜框）。"""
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

    tpl = _BREAKOUT_TEMPLATES.get(breakout_template, _BREAKOUT_TEMPLATES["header_254"])
    ordered_probes, diff_nets = _order_probes_for_breakout(list(probe_plan.probes))
    n_probes = len(ordered_probes)
    pitch_mm = float(tpl["pitch_mm"])
    cx_mm = (c_min_x + c_max_x) / 2.0
    start_x_mm = cx_mm - ((n_probes - 1) * pitch_mm) / 2.0
    header_y_mm = c_min_y + 3.5
    header_coords_mm: list[tuple[float, float]] = []
    header_pads_mil = []
    net_rules: dict[str, dict[str, Any]] = {}
    for i, pr in enumerate(ordered_probes):
        hx = round(start_x_mm + i * pitch_mm, 4)
        hy = round(header_y_mm, 4)
        cat = "diff" if pr.net in diff_nets else classify_carrier_net(pr.net)
        trace_w = 0.8 if cat == "power" else 0.25
        tag = "[DIFF]" if pr.net in diff_nets else ("[PWR]" if cat == "power" else ("[DBG]" if cat == "debug" else ""))
        net_rules[pr.net] = {"category": cat, "trace_width_mm": trace_w, "tag": tag}
        header_coords_mm.append((hx, hy))
        header_pads_mil.append(
            {
                "padNumber": f"H{i + 1}",
                "net": pr.net,
                "category": cat,
                "tag": tag,
                "traceWidthMm": trace_w,
                "padMm": float(tpl["pad_mm"]),
                "drillMm": float(tpl["drill_mm"]),
                "x": round(hx * MM_TO_MIL, 2),
                "y": round(hy * MM_TO_MIL, 2),
            }
        )

    # bnc_banana 模板额外附加 4mm 大电流香蕉/BNC 测试柱（电源 + GND）
    if breakout_template == "bnc_banana":
        post_pitch = float(tpl.get("post_pitch_mm", 19.05))
        pwr_nets = []
        for pr in ordered_probes:
            if classify_carrier_net(pr.net) == "power" and pr.net not in pwr_nets:
                pwr_nets.append(pr.net)
        for idx, pnet in enumerate(pwr_nets[:2]):
            px = round(cx_mm + (idx - 0.5) * post_pitch, 4)
            py = round(c_max_y - 3.5, 4)
            header_pads_mil.append(
                {
                    "padNumber": f"BNC{idx + 1}",
                    "net": pnet,
                    "category": "power",
                    "tag": "[PWR_POST]",
                    "traceWidthMm": 0.8,
                    "padMm": 6.4,
                    "drillMm": 4.1,
                    "x": round(px * MM_TO_MIL, 2),
                    "y": round(py * MM_TO_MIL, 2),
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
    breakout_template: BreakoutTemplate = "header_254",
    enable_gnd_pour: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """计算 1:1 镜像针床底板几何并构造供嘉立创EDA原生 API 消费的 args（SSOT）。"""
    if not probe_plan.probes:
        raise LcedaCliError("NO_PROBES", "probe_plan 中没有任何可放置的探针。")

    name = carrier_name or f"JigCarrier_{dut_ir.project_name}"
    geom = compute_carrier_geometry(
        dut_ir,
        probe_plan,
        margin_mm=margin_mm,
        outline_mode=outline_mode,
        breakout_template=breakout_template,
    )
    silkscreen_specs = build_carrier_silkscreen_specs(dut_ir, probe_plan, geom)
    has_gnd = any("GND" in (p.net or "").upper() for p in probe_plan.probes)
    oret = geom["outline_rect_mil"]
    ox, oy, ow, oh = float(oret["xLeft"]), float(oret["yTop"]), float(oret["w"]), float(oret["h"])
    pour_poly_src = ["R", round(ox + 20.0, 2), round(oy - 20.0, 2), round(max(100.0, ow - 40.0), 2), round(max(100.0, oh - 40.0), 2), 0, 0]
    geom["breakout_template"] = breakout_template
    geom["enable_gnd_pour"] = bool(enable_gnd_pour and has_gnd)
    geom["net_rules"] = {
        h["net"]: {
            "category": h.get("category", "signal"),
            "trace_width_mm": h.get("traceWidthMm", 0.25),
            "tag": h.get("tag", ""),
        }
        for h in geom["header_pads_mil"]
    }
    args: dict[str, Any] = {
        "projectUuid": dut_ir.project_uuid,
        "dutPcbUuid": dut_ir.pcb_uuid,
        "carrierName": name,
        "breakoutTemplate": breakout_template,
        "outlineMil": geom["outline_rect_mil"],
        "outlinePolyFlat": geom["outline_poly_flat"] if outline_mode == "polygon" else [],
        "dutRefMil": geom["dut_ref_rect_mil"],
        "dutRefPolyFlat": geom["dut_ref_poly_flat"],
        "mountingHolesMil": geom["mounting_holes_mil"],
        "probesMil": geom["probes_mil"],
        "headerPadsMil": geom["header_pads_mil"],
        "silkscreenSpecs": silkscreen_specs,
        "runAutoroute": run_autoroute,
        "enableGndPour": bool(enable_gnd_pour),
        "hasGndNet": has_gnd,
        "pourPolygonSource": pour_poly_src,
    }
    return geom, args


_EXPORT_CARRIER_FAB_JS = r"""
const stem = String(ARGS.stem || 'carrier_pcb');
const targetUuid = ARGS.carrierPcbUuid || null;
if (targetUuid) {
  try {
    const tabId = await eda.dmt_EditorControl.openDocument(targetUuid);
    if (tabId) await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000);
  } catch (_) {}
}

async function fileToB64(file) {
  if (!file) return null;
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return {
    name: file.name || '',
    type: file.type || '',
    size: bytes.length,
    b64: btoa(binary),
  };
}

const out = { gerber: null, bom: null, pnp: null, errors: [] };
try {
  const g = await eda.pcb_ManufactureData.getGerberFile(stem + '_Gerber', false, 'mm', { integerNumber: 4, decimalNumber: 5 });
  out.gerber = await fileToB64(g);
} catch (e) { out.errors.push('gerber: ' + String(e && e.message ? e.message : e)); }

try {
  const b = await eda.pcb_ManufactureData.getBomFile(stem + '_BOM', 'csv');
  out.bom = await fileToB64(b);
} catch (e) { out.errors.push('bom: ' + String(e && e.message ? e.message : e)); }

try {
  const p = await eda.pcb_ManufactureData.getPickAndPlaceFile(stem + '_PnP', 'csv', 'mm');
  out.pnp = await fileToB64(p);
} catch (e) { out.errors.push('pnp: ' + String(e && e.message ? e.message : e)); }

return out;
"""


def _normalize_jlc_csv_to_utf8(raw_bytes: bytes) -> bytes:
    """将嘉立创EDA导出的 UTF-16LE 制表符分隔 CSV 规范化为标准 UTF-8 逗号分隔 CSV。"""
    import csv
    import io

    if raw_bytes.startswith(b"\xff\xfe"):
        text = raw_bytes.decode("utf-16-le", errors="replace").lstrip("\ufeff")
        delimiter = "\t" if "\t" in text else ","
    elif raw_bytes.startswith(b"\xfe\xff"):
        text = raw_bytes.decode("utf-16-be", errors="replace").lstrip("\ufeff")
        delimiter = "\t" if "\t" in text else ","
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        delimiter = "\t" if ("\t" in text and "," not in text.splitlines()[0]) else ","

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in reader:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def export_carrier_fab_pack(
    client: LcedaClient,
    session_id: str,
    out_dir: Any,
    stem: str = "carrier_pcb",
    *,
    carrier_pcb_uuid: str | None = None,
) -> dict[str, Any]:
    """调用 嘉立创EDA CLI 一键导出测试底板 Gerber + BOM + 贴片坐标，打包为 carrier_fab_pack.zip。"""
    import base64
    import json
    import zipfile
    from pathlib import Path

    safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:48] or "carrier_pcb"
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)

    raw = client.invoke(
        session_id,
        _EXPORT_CARRIER_FAB_JS,
        args={"stem": safe_stem, "carrierPcbUuid": carrier_pcb_uuid},
        timeout_ms=120000,
    )

    entries: dict[str, dict[str, Any]] = {}
    zip_path = dest / f"{safe_stem}_carrier_fab_pack.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        g = raw.get("gerber")
        if isinstance(g, dict) and g.get("b64"):
            g_bytes = base64.b64decode(g["b64"])
            g_name = f"{safe_stem}_Gerber.zip"
            zf.writestr(g_name, g_bytes)
            entries["gerber"] = {"file": g_name, "bytes": len(g_bytes)}

        b = raw.get("bom")
        if isinstance(b, dict) and b.get("b64"):
            b_raw = base64.b64decode(b["b64"])
            b_utf8 = _normalize_jlc_csv_to_utf8(b_raw)
            b_name = f"{safe_stem}_BOM.csv"
            zf.writestr(b_name, b_utf8)
            entries["bom"] = {"file": b_name, "bytes": len(b_utf8), "raw_bytes": len(b_raw)}

        p = raw.get("pnp")
        if isinstance(p, dict) and p.get("b64"):
            p_raw = base64.b64decode(p["b64"])
            p_utf8 = _normalize_jlc_csv_to_utf8(p_raw)
            p_name = f"{safe_stem}_PickAndPlace.csv"
            zf.writestr(p_name, p_utf8)
            entries["pnp"] = {"file": p_name, "bytes": len(p_utf8), "raw_bytes": len(p_raw)}

        manifest = {
            "stem": safe_stem,
            "carrier_pcb_uuid": carrier_pcb_uuid,
            "files": entries,
            "errors": list(raw.get("errors") or []),
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    return {
        "ok": bool(entries),
        "zip_path": str(zip_path.resolve()),
        "zip_bytes": int(zip_path.stat().st_size),
        "manifest": manifest,
    }


def generate_carrier_pcb(
    client: LcedaClient,
    session_id: str,
    dut_ir: DutIR,
    probe_plan: ProbePlan,
    carrier_name: str | None = None,
    margin_mm: float = 8.0,
    run_autoroute: bool = True,
    outline_mode: Literal["polygon", "rect"] = "polygon",
    breakout_template: BreakoutTemplate = "header_254",
    enable_gnd_pour: bool = True,
) -> CarrierPcbResult:
    """生成 1:1 镜像针床测试底板 PCB 并执行自动布线与 0-DRC 校验。"""
    geom, eda_args = prepare_carrier_pcb_args(
        dut_ir,
        probe_plan,
        carrier_name=carrier_name,
        margin_mm=margin_mm,
        run_autoroute=run_autoroute,
        outline_mode=outline_mode,
        breakout_template=breakout_template,
        enable_gnd_pour=enable_gnd_pour,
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
