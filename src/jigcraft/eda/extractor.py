"""嘉立创EDA 工程几何与网表抽取器（支持 live CLI 与离线 .eprj3 / .epcb2 双源接入）。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
    ViaRecord,
)

MIL_TO_MM = 0.0254

# 常见封装高度查询表 (mm)，用于无 3D 模型时的确定性回退估算
PACKAGE_HEIGHT_TABLE_MM: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"TYPE[-_]?C|USB[-_]?C", re.I), 3.26),
    (re.compile(r"PH2\.0|JST[-_]?PH|XH2\.54|B\d+B[-_]?PH|PH[-_]?K[-_]?S", re.I), 6.00),
    (re.compile(r"MSK12C02|SW[-_]?SLIDE|SLIDE[-_]?SW", re.I), 1.60),
    (re.compile(r"TACT|SW[-_]?PUSH|TS-1187", re.I), 2.50),
    (re.compile(r"HDR|HEADER|PIN[-_]?2\.54|2\.54[-_]?1X", re.I), 8.50),
    (re.compile(r"ESP32[-_]?WROOM|ESP[-_]?12", re.I), 3.30),
    (re.compile(r"SOP[-_]?8|SOIC[-_]?8", re.I), 1.75),
    (re.compile(r"SOP[-_]?16|SOIC[-_]?16", re.I), 1.75),
    (re.compile(r"TSSOP|SSOP|MSOP", re.I), 1.15),
    (re.compile(r"QFN|DFN", re.I), 0.90),
    (re.compile(r"QFP|LQFP", re.I), 1.60),
    (re.compile(r"SOT[-_]?23[-_]?6|SOT23[-_]?6", re.I), 1.45),
    (re.compile(r"SOT[-_]?23", re.I), 1.15),
    (re.compile(r"SOT[-_]?223", re.I), 1.80),
    (re.compile(r"LED[-_]?0805|0805", re.I), 1.10),
    (re.compile(r"0603", re.I), 0.85),
    (re.compile(r"0402", re.I), 0.55),
    (re.compile(r"1206", re.I), 1.25),
    (re.compile(r"SOD[-_]?123|SMA|SMB", re.I), 2.20),
]

DEFAULT_COMPONENT_HEIGHT_MM = 2.00


def estimate_package_height_mm(footprint: str, name: str = "") -> tuple[float, str]:
    """根据封装名/器件名查找内置高度表，返回 (height_mm, height_source)。"""
    probe = f"{footprint} {name}".strip()
    for pat, height in PACKAGE_HEIGHT_TABLE_MM:
        if pat.search(probe):
            return height, "package_table"
    return DEFAULT_COMPONENT_HEIGHT_MM, "default_fallback"


def _sample_rounded_rect_mm(
    x_mil: float,
    y_mil: float,
    w_mil: float,
    h_mil: float,
    radius_mil: float = 0.0,
    arc_steps: int = 8,
) -> list[tuple[float, float]]:
    """将 EasyEDA ['R', x, y, w, h, rot, radius] (Y 轴向上，(x,y) 为左上角) 转为 CCW mm 顶点环。"""
    x0 = x_mil * MIL_TO_MM
    y_top = y_mil * MIL_TO_MM
    w = abs(w_mil) * MIL_TO_MM
    h = abs(h_mil) * MIL_TO_MM
    x1 = x0 + w
    y_bot = y_top - h
    r = min(max(0.0, radius_mil * MIL_TO_MM), w / 2.0, h / 2.0)

    if r < 1e-4:
        return [(x0, y_bot), (x1, y_bot), (x1, y_top), (x0, y_top)]

    pts: list[tuple[float, float]] = []
    # 逆时针四角圆弧：左下 -> 右下 -> 右上 -> 左上
    corners = [
        (x0 + r, y_bot + r, math.pi, 1.5 * math.pi),
        (x1 - r, y_bot + r, 1.5 * math.pi, 2.0 * math.pi),
        (x1 - r, y_top - r, 0.0, 0.5 * math.pi),
        (x0 + r, y_top - r, 0.5 * math.pi, math.pi),
    ]
    for cx, cy, a0, a1 in corners:
        for i in range(arc_steps + 1):
            ang = a0 + (a1 - a0) * (i / arc_steps)
            pts.append((round(cx + r * math.cos(ang), 4), round(cy + r * math.sin(ang), 4)))
    return pts


def _parse_polygon_to_points_mm(poly_raw: Any) -> list[tuple[float, float]]:
    """解析 EasyEDA 多边形数据源为 mm 坐标点列。"""
    if not poly_raw:
        return []
    if isinstance(poly_raw, list) and len(poly_raw) >= 5 and poly_raw[0] == "R":
        x = float(poly_raw[1])
        y = float(poly_raw[2])
        w = float(poly_raw[3])
        h = float(poly_raw[4])
        r = float(poly_raw[6]) if len(poly_raw) > 6 and poly_raw[6] is not None else 0.0
        return _sample_rounded_rect_mm(x, y, w, h, r)

    if isinstance(poly_raw, list) and len(poly_raw) >= 4 and poly_raw[0] == "CIRCLE":
        cx = float(poly_raw[1]) * MIL_TO_MM
        cy = float(poly_raw[2]) * MIL_TO_MM
        r = float(poly_raw[3]) * MIL_TO_MM
        return [
            (round(cx + r * math.cos(2 * math.pi * i / 32), 4), round(cy + r * math.sin(2 * math.pi * i / 32), 4))
            for i in range(32)
        ]

    # 处理 [x0, y0, 'L', x1, y1, ...] 或纯数字对 [x0, y0, x1, y1, ...]
    pts: list[tuple[float, float]] = []
    if isinstance(poly_raw, list):
        if all(isinstance(v, dict) and "x" in v and "y" in v for v in poly_raw):
            for v in poly_raw:
                pts.append((round(float(v["x"]) * MIL_TO_MM, 4), round(float(v["y"]) * MIL_TO_MM, 4)))
            return pts

        nums: list[float] = []
        i = 0
        while i < len(poly_raw):
            item = poly_raw[i]
            if isinstance(item, (int, float)):
                nums.append(float(item))
                if len(nums) == 2:
                    pts.append((round(nums[0] * MIL_TO_MM, 4), round(nums[1] * MIL_TO_MM, 4)))
                    nums.clear()
                i += 1
            elif isinstance(item, str):
                # 跳过命令符 'L' / 'ARC' 等；若为 ARC 暂取终点坐标
                nums.clear()
                i += 1
            else:
                i += 1
    return pts


def _compute_bbox(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4))


def _is_mounting_hole_pad(pad: PadRecord) -> bool:
    if pad.hole_diameter_mm <= 0:
        return False
    if not pad.plated and pad.hole_diameter_mm >= 1.5:
        return True
    if re.match(r"^M?H\d*$", pad.designator.strip(), re.I) and pad.hole_diameter_mm >= 1.5:
        return True
    if not pad.designator and pad.hole_diameter_mm >= 1.8 and pad.net in ("", "GND"):
        return True
    return False


def _normalize_pad_side(layer_id: int, hole_dia_mm: float) -> str:
    if layer_id == 12 or hole_dia_mm > 0:
        return "through"
    if layer_id == 2:
        return "bottom"
    return "top"


def _extract_pad_dims_mm(pad_shape_raw: Any) -> tuple[str, float, float]:
    if not isinstance(pad_shape_raw, list) or not pad_shape_raw:
        return "ELLIPSE", 1.0, 1.0
    shape = str(pad_shape_raw[0])
    if shape == "NGON" and len(pad_shape_raw) >= 2:
        d = round(abs(float(pad_shape_raw[1])) * MIL_TO_MM, 4)
        return shape, d, d
    if shape == "POLYGON" and len(pad_shape_raw) >= 2:
        pts = _parse_polygon_to_points_mm(pad_shape_raw[1])
        if len(pts) >= 3:
            bx0, by0, bx1, by1 = _compute_bbox(pts)
            return shape, round(bx1 - bx0, 4), round(by1 - by0, 4)
        return shape, 1.0, 1.0
    if len(pad_shape_raw) >= 3:
        w = round(abs(float(pad_shape_raw[1])) * MIL_TO_MM, 4)
        h = round(abs(float(pad_shape_raw[2])) * MIL_TO_MM, 4)
        if shape == "ELLIPSE" and min(w, h) < 0.1 and max(w, h) >= 0.5:
            d = max(w, h)
            return shape, d, d
        return shape, w, h
    return "ELLIPSE", 1.0, 1.0


def _extract_hole_mm(hole_raw: Any) -> float:
    if isinstance(hole_raw, list) and len(hole_raw) >= 2:
        try:
            return round(abs(float(hole_raw[1])) * MIL_TO_MM, 4)
        except (TypeError, ValueError):
            return 0.0
    if isinstance(hole_raw, (int, float)):
        return round(abs(float(hole_raw)) * MIL_TO_MM, 4)
    return 0.0


def _build_dut_ir_from_raw(raw: dict[str, Any], source_mode: str) -> DutIR:
    warnings: list[str] = list(raw.get("warnings") or [])

    # 1. 板框
    outlines_raw = raw.get("outlines") or []
    best_pts: list[tuple[float, float]] = []
    best_raw: list[Any] | None = None
    best_area = -1.0
    for item in outlines_raw:
        pts = _parse_polygon_to_points_mm(item)
        if len(pts) >= 3:
            min_x, min_y, max_x, max_y = _compute_bbox(pts)
            area = (max_x - min_x) * (max_y - min_y)
            if area > best_area:
                best_area = area
                best_pts = pts
                best_raw = item if isinstance(item, list) else None

    if len(best_pts) < 3:
        raise LcedaCliError("OUTLINE_NOT_FOUND", "未在板框层 (Layer 11) 提取到有效闭合板框轮廓。")

    bbox = _compute_bbox(best_pts)
    outline = BoardOutline(
        points_mm=best_pts,
        bbox_mm=bbox,
        width_mm=round(bbox[2] - bbox[0], 4),
        height_mm=round(bbox[3] - bbox[1], 4),
        thickness_mm=float(raw.get("thickness_mm", 1.6)),
        raw_source=best_raw,
    )

    # 2. 焊盘（合并器件引脚焊盘与独立焊盘并去重）
    pad_map: dict[str, PadRecord] = {}
    mounting_holes: list[MountingHole] = []
    comp_pad_coords: dict[str, list[tuple[float, float, float, float]]] = {}

    for p in raw.get("pads") or []:
        pid = str(p.get("primitiveId") or "")
        if not pid:
            continue
        layer_id = int(p.get("layer", 1))
        hole_mm = _extract_hole_mm(p.get("hole"))
        shape, w_mm, h_mm = _extract_pad_dims_mm(p.get("pad"))
        side = _normalize_pad_side(layer_id, hole_mm)
        plated = bool(p.get("metallization", True))
        pad_type = int(p.get("padType", 0))
        x_mm = round(float(p.get("x", 0.0)) * MIL_TO_MM, 4)
        y_mm = round(float(p.get("y", 0.0)) * MIL_TO_MM, 4)
        designator = str(p.get("designator") or "")
        net = str(p.get("net") or "")

        rec = PadRecord(
            primitive_id=pid,
            designator=designator,
            pad_number=str(p.get("padNumber") or ""),
            net=net,
            layer_id=layer_id,
            side=side,  # type: ignore[arg-type]
            x_mm=x_mm,
            y_mm=y_mm,
            rotation_deg=float(p.get("rotation", 0.0)),
            width_mm=w_mm,
            height_mm=h_mm,
            shape=shape,
            hole_diameter_mm=hole_mm,
            plated=plated,
            pad_type=pad_type,
            is_exposed_bottom=False,
        )
        is_mh = _is_mounting_hole_pad(rec)
        if is_mh:
            mounting_holes.append(
                MountingHole(
                    id=pid,
                    x_mm=x_mm,
                    y_mm=y_mm,
                    diameter_mm=hole_mm,
                    plated=plated,
                    source="pad",
                )
            )
        rec.is_exposed_bottom = (side in ("bottom", "through")) and (pad_type != 2) and (not is_mh)

        if pid not in pad_map or (not pad_map[pid].designator and designator):
            pad_map[pid] = rec

        comp_id = str(p.get("componentId") or "")
        if comp_id:
            comp_pad_coords.setdefault(comp_id, []).append((x_mm, y_mm, w_mm, h_mm))

    pads = list(pad_map.values())

    # 3. 过孔
    vias: list[ViaRecord] = []
    for v in raw.get("vias") or []:
        pid = str(v.get("primitiveId") or "")
        if not pid:
            continue
        vias.append(
            ViaRecord(
                primitive_id=pid,
                net=str(v.get("net") or ""),
                x_mm=round(float(v.get("x", 0.0)) * MIL_TO_MM, 4),
                y_mm=round(float(v.get("y", 0.0)) * MIL_TO_MM, 4),
                diameter_mm=round(abs(float(v.get("diameter", 24.0))) * MIL_TO_MM, 4),
                hole_diameter_mm=round(abs(float(v.get("holeDiameter", 12.0))) * MIL_TO_MM, 4),
                tented_bottom=bool(v.get("tentedBottom", True)),
            )
        )

    # 4. 器件与高度估计
    components: list[ComponentRecord] = []
    for c in raw.get("components") or []:
        cid = str(c.get("primitiveId") or "")
        layer_id = int(c.get("layer", 1))
        side = "bottom" if layer_id == 2 else "top"
        cx = round(float(c.get("x", 0.0)) * MIL_TO_MM, 4)
        cy = round(float(c.get("y", 0.0)) * MIL_TO_MM, 4)
        fp = str(c.get("footprint") or "")
        name = str(c.get("name") or "")
        has_3d = bool(c.get("model3D"))
        height_mm, h_src = estimate_package_height_mm(fp, name)
        if not has_3d and h_src == "default_fallback":
            warnings.append(f"ESTIMATED_HEIGHT: {c.get('designator', cid)} 缺少 3D 模型与封装匹配，使用默认高度 {height_mm}mm")

        pad_boxes = comp_pad_coords.get(cid, [])
        if pad_boxes:
            min_px = min(px - pw / 2.0 for px, _, pw, _ in pad_boxes) - 0.3
            min_py = min(py - ph / 2.0 for _, py, _, ph in pad_boxes) - 0.3
            max_px = max(px + pw / 2.0 for px, _, pw, _ in pad_boxes) + 0.3
            max_py = max(py + ph / 2.0 for _, py, _, ph in pad_boxes) + 0.3
            comp_bbox = (round(min_px, 4), round(min_py, 4), round(max_px, 4), round(max_py, 4))
        else:
            comp_bbox = (round(cx - 1.0, 4), round(cy - 1.0, 4), round(cx + 1.0, 4), round(cy + 1.0, 4))

        components.append(
            ComponentRecord(
                primitive_id=cid,
                designator=str(c.get("designator") or ""),
                name=name,
                footprint=fp,
                side=side,  # type: ignore[arg-type]
                x_mm=cx,
                y_mm=cy,
                rotation_deg=float(c.get("rotation", 0.0)),
                bbox_mm=comp_bbox,
                height_mm=height_mm,
                height_source=h_src,  # type: ignore[arg-type]
                has_3d_model=has_3d,
                supplier_id=str(c.get("supplierId") or ""),
            )
        )

    # 5. 网表索引
    nets: dict[str, list[str]] = {}
    for p in pads:
        if p.net:
            nets.setdefault(p.net, []).append(p.primitive_id)

    return DutIR(
        project_name=str(raw.get("projectName") or "untitled"),
        project_uuid=raw.get("projectUuid"),
        pcb_uuid=raw.get("pcbUuid"),
        source_mode=source_mode,  # type: ignore[arg-type]
        lceda_version=raw.get("lcedaVersion"),
        outline=outline,
        mounting_holes=mounting_holes,
        pads=pads,
        vias=vias,
        components=components,
        nets=nets,
        warnings=warnings,
    )


_LIVE_EXTRACT_JS = r"""
const user = await eda.sys_Environment.getUserInfo();
if (!user || !user.uuid) {
  throw new Error('NOT_LOGGED_IN: 请先在嘉立创EDA桌面客户端窗口登录账号后再执行抽取。');
}

const targetProjectUuid = ARGS.projectUuid || null;
const targetPcbUuid = ARGS.pcbUuid || null;

let curProj = null;
try { curProj = await eda.dmt_Project.getCurrentProjectInfo(); } catch (_) {}

if (targetProjectUuid && (!curProj || curProj.uuid !== targetProjectUuid)) {
  await eda.dmt_Project.openProject(targetProjectUuid);
  await eda.dmt_Project.waitForReady(targetProjectUuid, 60000);
  curProj = await eda.dmt_Project.getCurrentProjectInfo();
}
if (!curProj) {
  throw new Error('NO_OPEN_PROJECT: 当前无打开的工程，请传入 --project-uuid。');
}

const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
if (!pcbs || pcbs.length === 0) {
  throw new Error('NO_PCB_IN_PROJECT: 当前工程中没有 PCB 文档。');
}

const pcbInfo = targetPcbUuid ? (pcbs.find(p => p.uuid === targetPcbUuid) || pcbs[0]) : pcbs[0];
const tabId = await eda.dmt_EditorControl.openDocument(pcbInfo.uuid);
if (tabId) {
  await eda.dmt_EditorControl.waitForDocumentReady(tabId, 60000);
}

// 1. 提取板框层 (Layer 11 = BOARD_OUTLINE)
// 注意: getAll(net, layer) 第一参数为 net，需传 '' 或无参后按 getState_Layer() 过滤
const allPolylines = await eda.pcb_PrimitivePolyline.getAll();
const outlineLines = (allPolylines || []).filter(l => (l.getState_Layer ? l.getState_Layer() : 0) === 11);
const outlines = [];
for (const line of outlineLines || []) {
  const poly = line.getState_Polygon ? line.getState_Polygon() : null;
  if (!poly) continue;
  if (typeof poly.getSource === 'function') {
    outlines.push(poly.getSource());
  } else if (Array.isArray(poly)) {
    outlines.push(poly);
  } else if (poly.polygon) {
    outlines.push(poly.polygon);
  }
}

// 2. 提取器件与器件关联焊盘
const rawComps = await eda.pcb_PrimitiveComponent.getAll();
const components = [];
const pads = [];
const seenPadIds = new Set();

function serializePad(pad, designator, componentId) {
  const pid = pad.getState_PrimitiveId();
  return {
    primitiveId: pid,
    componentId: componentId || '',
    designator: designator || '',
    padNumber: pad.getState_PadNumber ? pad.getState_PadNumber() : '',
    net: pad.getState_Net ? (pad.getState_Net() || '') : '',
    layer: pad.getState_Layer ? pad.getState_Layer() : 1,
    x: pad.getState_X ? pad.getState_X() : 0,
    y: pad.getState_Y ? pad.getState_Y() : 0,
    rotation: pad.getState_Rotation ? pad.getState_Rotation() : 0,
    pad: pad.getState_Pad ? pad.getState_Pad() : ['ELLIPSE', 40, 40],
    hole: pad.getState_Hole ? pad.getState_Hole() : null,
    metallization: pad.getState_Metallization ? pad.getState_Metallization() : true,
    padType: pad.getState_PadType ? pad.getState_PadType() : 0,
  };
}

for (const c of rawComps || []) {
  const cid = c.getState_PrimitiveId();
  const designator = c.getState_Designator ? (c.getState_Designator() || '') : '';
  const fpObj = c.getState_Footprint ? c.getState_Footprint() : null;
  const fpName = typeof fpObj === 'string' ? fpObj : (fpObj && (fpObj.name || fpObj.title || fpObj.uuid)) || '';
  const model3D = c.getState_Model3D ? c.getState_Model3D() : null;
  components.push({
    primitiveId: cid,
    designator,
    name: c.getState_Name ? (c.getState_Name() || '') : '',
    footprint: String(fpName || ''),
    layer: c.getState_Layer ? c.getState_Layer() : 1,
    x: c.getState_X ? c.getState_X() : 0,
    y: c.getState_Y ? c.getState_Y() : 0,
    rotation: c.getState_Rotation ? c.getState_Rotation() : 0,
    model3D: model3D ? true : false,
    supplierId: c.getState_SupplierId ? (c.getState_SupplierId() || '') : '',
  });

  let pins = null;
  try {
    pins = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
  } catch (_) {}
  if ((!pins || pins.length === 0) && typeof c.getAllPins === 'function') {
    try { pins = await c.getAllPins(); } catch (_) {}
  }
  for (const p of pins || []) {
    const sp = serializePad(p, designator, cid);
    if (!seenPadIds.has(sp.primitiveId)) {
      seenPadIds.add(sp.primitiveId);
      pads.push(sp);
    }
  }
}

// 3. 提取独立焊盘并去重
const standalonePads = await eda.pcb_PrimitivePad.getAll();
for (const p of standalonePads || []) {
  const pid = p.getState_PrimitiveId();
  if (!seenPadIds.has(pid)) {
    seenPadIds.add(pid);
    pads.push(serializePad(p, '', ''));
  }
}

// 4. 提取过孔
const rawVias = await eda.pcb_PrimitiveVia.getAll();
const vias = [];
for (const v of rawVias || []) {
  vias.push({
    primitiveId: v.getState_PrimitiveId(),
    net: v.getState_Net ? (v.getState_Net() || '') : '',
    x: v.getState_X ? v.getState_X() : 0,
    y: v.getState_Y ? v.getState_Y() : 0,
    diameter: v.getState_Diameter ? v.getState_Diameter() : 24,
    holeDiameter: v.getState_HoleDiameter ? v.getState_HoleDiameter() : 12,
    tentedBottom: true,
  });
}

return {
  lcedaVersion: eda.sys_Environment.getEditorCurrentVersion(),
  projectName: curProj.friendlyName || curProj.name || 'untitled',
  projectUuid: curProj.uuid,
  pcbUuid: pcbInfo.uuid,
  outlines,
  components,
  pads,
  vias,
  warnings: [],
};
"""


def extract_from_cli(
    client: LcedaClient,
    session_id: str,
    project_uuid: str | None = None,
    pcb_uuid: str | None = None,
) -> DutIR:
    """通过运行中的 lceda-pro CLI 会话抽取真实 PCB 工程为 DutIR。"""
    raw = client.invoke(
        session_id,
        _LIVE_EXTRACT_JS,
        args={"projectUuid": project_uuid, "pcbUuid": pcb_uuid},
        timeout_ms=90000,
    )
    if not isinstance(raw, dict):
        raise LcedaCliError("INVALID_EXTRACT_RESULT", f"抽取返回非对象: {type(raw)}")
    return _build_dut_ir_from_raw(raw, source_mode="lceda_cli")


def extract_from_eprj3(path: str | Path) -> DutIR:
    """离线解析 .eprj3 文件夹或 .epcb2 行流文件为 DutIR。"""
    p = Path(path)
    if not p.exists():
        raise LcedaCliError("PATH_NOT_FOUND", f"输入路径不存在: {path}")

    epcb2_file: Path | None = None
    project_name = p.stem
    if p.is_file() and p.suffix.lower() == ".epcb2":
        epcb2_file = p
    elif p.is_dir():
        proj_json = p / "project.json"
        if proj_json.is_file():
            try:
                meta = json.loads(proj_json.read_text(encoding="utf-8"))
                project_name = str(meta.get("friendlyName") or meta.get("name") or project_name)
            except Exception:
                pass
        candidates = list(p.rglob("*.epcb2"))
        if candidates:
            epcb2_file = candidates[0]

    if epcb2_file is None or not epcb2_file.is_file():
        raise LcedaCliError("EPCB2_NOT_FOUND", f"未在 {path} 中找到 .epcb2 设计文件。")

    outlines: list[Any] = []
    pads: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []

    for line in epcb2_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or not line.startswith("["):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, list) or not rec:
            continue
        rtype = rec[0]
        if rtype == "POLY" and len(rec) >= 5 and rec[4] == 11:
            outlines.append(rec[5] if len(rec) > 5 else [])
        elif rtype == "PAD" and len(rec) >= 12:
            pads.append(
                {
                    "primitiveId": str(rec[1]),
                    "net": str(rec[3] or ""),
                    "layer": int(rec[4]),
                    "padNumber": str(rec[5] or ""),
                    "x": float(rec[6]),
                    "y": float(rec[7]),
                    "rotation": float(rec[8]),
                    "hole": rec[9],
                    "pad": rec[10],
                    "metallization": True,
                    "padType": 0,
                }
            )
        elif rtype == "VIA" and len(rec) >= 8:
            vias.append(
                {
                    "primitiveId": str(rec[1]),
                    "net": str(rec[3] or ""),
                    "x": float(rec[4]),
                    "y": float(rec[5]),
                    "holeDiameter": float(rec[6]),
                    "diameter": float(rec[7]),
                    "tentedBottom": True,
                }
            )
        elif rtype == "COMPONENT" and len(rec) >= 8:
            components.append(
                {
                    "primitiveId": str(rec[1]),
                    "layer": int(rec[3]),
                    "x": float(rec[4]),
                    "y": float(rec[5]),
                    "rotation": float(rec[6]),
                    "designator": str(rec[7] or ""),
                    "footprint": str(rec[8]) if len(rec) > 8 else "",
                    "name": "",
                    "model3D": False,
                }
            )

    return _build_dut_ir_from_raw(
        {
            "projectName": project_name,
            "outlines": outlines,
            "pads": pads,
            "vias": vias,
            "components": components,
            "warnings": [],
        },
        source_mode="eprj3_offline",
    )
