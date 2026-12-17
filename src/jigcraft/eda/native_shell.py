"""嘉立创EDA专业版原生 3D 外壳 (.epcb2 SHELL / CREASE / SHELL_ENTITY) 生成与校验器。

依据 `lceda-pro doc format` 官方契约生成标准 `.epcb2` 3D 外壳记录流：
- `SHELL` (`TPcbShell`)：支持 `T&B`（上下壳）与 `DRAWER`（推盖）两种模式
- `CREASE` (`TPcbCrease`)：侧面基准线，定位边缘接口侧壁开孔
- `SHELL_ENTITY` (`TPcbShellEntity`)：替代已废弃 `SHELLCUT`，生成侧面/底面挖槽与顶面安全下压实体
- 支持调用 `lceda-pro format validate` 强门禁校验，以及在线 `get3DShellFile` 导出
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from shapely.geometry import Polygon as ShapelyPolygon
from shapely.geometry.polygon import orient

from jigcraft.cad.builder_b123d import (
    JigParams,
    compute_clamp_bosses,
    compute_inner_height_mm,
)
from jigcraft.eda.dut_audit import classify_connector
from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.ir.models import PROBE_SPECS, DutIR, ProbePlan

MM_TO_MIL = 1.0 / 0.0254


class NativeShellResult(BaseModel):
    """原生 .epcb2 3D 外壳生成与格式校验结果。"""

    epcb2_path: str
    project_name: str
    shell_type: Literal["T&B", "DRAWER"]
    shell_id: str
    crease_count: int
    slot_count: int
    entity_count: int
    validated: bool = False
    validation_ok: bool | None = None
    validation_summary: dict[str, Any] = Field(default_factory=dict)
    exported_3d_path: str | None = None


def _hex16(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _poly_to_epcb2_single_cw(points_mm: list[tuple[float, float]]) -> list[Any]:
    """将 mm 多边形转为顺时针 (CW) mil 单多边形指令数组 `[x0, y0, 'L', x1, y1, ..., 'L', x0, y0]`。"""
    poly = ShapelyPolygon(points_mm)
    if not poly.is_valid:
        poly = poly.buffer(0)
    cw_poly = orient(poly, sign=-1.0)
    pts = list(cw_poly.exterior.coords)[:-1]
    if len(pts) < 3:
        return []
    out: list[Any] = []
    for idx, (px, py) in enumerate(pts):
        if idx > 0:
            out.append("L")
        out.extend([round(float(px) * MM_TO_MIL, 2), round(float(py) * MM_TO_MIL, 2)])
    out.append("L")
    out.extend([round(float(pts[0][0]) * MM_TO_MIL, 2), round(float(pts[0][1]) * MM_TO_MIL, 2)])
    return out


def _rect_to_epcb2_single_cw(x0_mm: float, y0_mm: float, x1_mm: float, y1_mm: float) -> list[Any]:
    return _poly_to_epcb2_single_cw(
        [(x0_mm, y0_mm), (x0_mm, y1_mm), (x1_mm, y1_mm), (x1_mm, y0_mm)]
    )


def _circle_to_epcb2_single_cw(cx_mm: float, cy_mm: float, r_mm: float, steps: int = 12) -> list[Any]:
    pts = [
        (
            round(cx_mm + r_mm * math.cos(-2.0 * math.pi * i / steps), 4),
            round(cy_mm + r_mm * math.sin(-2.0 * math.pi * i / steps), 4),
        )
        for i in range(steps)
    ]
    return _poly_to_epcb2_single_cw(pts)


def _rec(header: dict[str, Any], body: dict[str, Any]) -> str:
    return (
        f"{json.dumps(header, ensure_ascii=False, separators=(',', ':'))}"
        f"||{json.dumps(body, ensure_ascii=False, separators=(',', ':'))}|"
    )


def build_native_shell_epcb2_lines(
    dut_ir: DutIR,
    probe_plan: ProbePlan | None = None,
    params: JigParams | None = None,
    shell_type: Literal["T&B", "DRAWER"] = "T&B",
    push_direction: Literal[
        "X_AXIS_POSITIVE", "X_AXIS_NEGATIVE", "Y_AXIS_POSITIVE", "Y_AXIS_NEGATIVE"
    ] = "X_AXIS_POSITIVE",
) -> tuple[list[str], dict[str, Any]]:
    """构建符合 EasyEDA Pro 3.0 规范的 .epcb2 3D 外壳记录流。"""
    p = params or JigParams(enclosure_mode=True)
    seed_prefix = f"{dut_ir.project_name}:{shell_type}"
    doc_uuid = _hex16(f"{seed_prefix}:doc")
    client_id = _hex16("eprj3-jigcraft-client")

    ticket = 1

    def next_ticket() -> int:
        nonlocal ticket
        t = ticket
        ticket += 1
        return t

    lines: list[str] = []

    # 1. DOCHEAD
    lines.append(
        _rec(
            {"type": "DOCHEAD", "ticket": next_ticket()},
            {
                "docType": "PCB",
                "client": client_id,
                "uuid": doc_uuid,
                "updateTime": 1767225600000,
                "version": "1767225600000",
            },
        )
    )

    # 2. CANVAS & META (符合 DOCHEAD -> CANVAS -> META -> 其他图元)
    lines.append(
        _rec(
            {"type": "CANVAS", "ticket": next_ticket(), "id": "CANVAS"},
            {
                "originX": 0,
                "originY": 0,
                "unit": "mm",
                "gridXSize": 5,
                "gridYSize": 5,
                "snapXSize": 5,
                "snapYSize": 5,
                "altSnapXSize": 1,
                "altSnapYSize": 1,
                "gridType": "OUTLETS",
                "multiGridType": "NONE",
                "multiGridRatio": 5,
                "highlightValue": 0.5,
                "layerBrightness": 1,
            },
        )
    )
    lines.append(
        _rec(
            {"type": "META", "ticket": next_ticket(), "id": "META"},
            {
                "title": f"{dut_ir.project_name}_Shell",
                "parent": "",
                "source": "",
                "board": doc_uuid,
                "zIndex": None,
            },
        )
    )

    # 3. 标准 LAYER 定义
    layer_defs = [
        (1, "TOP", "Top Layer", "#FF0000"),
        (2, "BOTTOM", "Bottom Layer", "#0000FF"),
        (11, "OUTLINE", "Board Outline Layer", "#FF00FF"),
        (53, "3D_SHELL_OUTLINE", "3D Shell Outline Layer", "#38BDF8"),
        (54, "3D_SHELL_TOP", "3D Shell Top Layer", "#A78BFA"),
        (55, "3D_SHELL_BOTTOM", "3D Shell Bottom Layer", "#34D399"),
    ]
    for lid, ltype, lname, color in layer_defs:
        lines.append(
            _rec(
                {"type": "LAYER", "ticket": next_ticket(), "id": f'["LAYER",{lid}]'},
                {
                    "layerType": ltype,
                    "layerName": lname,
                    "use": True,
                    "show": True,
                    "locked": False,
                    "activeColor": color,
                    "activateTransparency": 1,
                    "inactiveColor": "#666666",
                    "inactiveTransparency": 0.5,
                },
            )
        )

    # 3. BOARD (单例板框) + Layer 11 POLY
    board_single_cw = _poly_to_epcb2_single_cw(dut_ir.outline.points_mm)
    lines.append(
        _rec(
            {"type": "BOARD", "ticket": next_ticket(), "id": "BOARD"},
            {"path": [board_single_cw]},
        )
    )
    lines.append(
        _rec(
            {"type": "POLY", "ticket": next_ticket(), "id": _hex16(f"{seed_prefix}:poly_outline")},
            {
                "partitionId": None,
                "groupId": 0,
                "layerId": 11,
                "locked": False,
                "zIndex": -1,
                "netName": "",
                "width": 10,
                "path": board_single_cw,
                "polyType": "BOARD_OUTLINE",
            },
        )
    )

    # 4. SHELL (TPcbShell, 无 layerId)
    # 保护壳模式下使用紧贴外壳边距 (enclosure_clearance_mm + wall_thickness_mm)，而非治具 8mm 大托盘边距
    shell_offset_mm = (
        (p.enclosure_clearance_mm + p.wall_thickness_mm)
        if p.enclosure_mode and probe_plan is None
        else p.margin_mm
    )
    dut_poly = ShapelyPolygon(dut_ir.outline.points_mm)
    if not dut_poly.is_valid:
        dut_poly = dut_poly.buffer(0)
    shell_poly = dut_poly.buffer(shell_offset_mm, join_style=1, quad_segs=6).simplify(0.05, preserve_topology=True)
    shell_pts = [(float(x), float(y)) for x, y in list(shell_poly.exterior.coords)[:-1]]
    shell_single_cw = _poly_to_epcb2_single_cw(shell_pts)

    inner_h = compute_inner_height_mm(dut_ir, p)
    pcb_t = dut_ir.outline.thickness_mm
    base_t = 1.8 if (p.enclosure_mode and probe_plan is None) else p.tray_base_thickness_mm
    bottom_h = base_t + pcb_t
    total_h = bottom_h + inner_h + p.lid_thickness_mm

    shell_id = _hex16(f"{seed_prefix}:shell")
    shell_body: dict[str, Any] = {
        "partitionId": None,
        "groupId": 0,
        "locked": False,
        "zIndex": -1,
        "shellType": shell_type,
        "shellHeight": round(total_h * MM_TO_MIL, 2),
        "pcbHeight": round(pcb_t * MM_TO_MIL, 2),
        "strokeWidth": 10,
        "path": [shell_single_cw],
        "thickness": round(p.wall_thickness_mm * MM_TO_MIL, 2),
    }
    if shell_type == "T&B":
        shell_body["bottomHeight"] = round(bottom_h * MM_TO_MIL, 2)
        shell_body["topInnerHeight"] = round(inner_h * MM_TO_MIL, 2)
        shell_body["bottomInnerHeight"] = round(max(0.8, base_t - 0.8) * MM_TO_MIL, 2)
    else:
        shell_body["direction"] = push_direction

    lines.append(_rec({"type": "SHELL", "ticket": next_ticket(), "id": shell_id}, shell_body))

    # 5. CREASE + 侧面连接器挖槽 SHELL_ENTITY (SLOT, layerId=53, 位于 CREASE 外侧展开面)
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    c_min_x = d_min_x - shell_offset_mm
    c_min_y = d_min_y - shell_offset_mm
    c_max_x = d_max_x + shell_offset_mm
    c_max_y = d_max_y + shell_offset_mm
    crease_pad = max(1.2, p.wall_thickness_mm)

    edge_lines_mm = {
        "left": (c_min_x - crease_pad, c_min_y, c_min_x - crease_pad, c_max_y),
        "right": (c_max_x + crease_pad, c_min_y, c_max_x + crease_pad, c_max_y),
        "bottom": (c_min_x, c_min_y - crease_pad, c_max_x, c_min_y - crease_pad),
        "top": (c_min_x, c_max_y + crease_pad, c_max_x, c_max_y + crease_pad),
    }
    edge_connectors: dict[str, list[tuple[str, tuple[float, float, float, float], float]]] = {}
    for comp in dut_ir.components:
        if comp.side != "top" or comp.bbox_mm is None:
            continue
        if classify_connector(comp.footprint, comp.name, comp.designator) != "side_entry":
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        dists = {
            "left": abs(bx0 - d_min_x),
            "right": abs(d_max_x - bx1),
            "bottom": abs(by0 - d_min_y),
            "top": abs(d_max_y - by1),
        }
        nearest_edge, edge_dist = min(dists.items(), key=lambda kv: kv[1])
        if edge_dist <= 5.0:
            edge_connectors.setdefault(nearest_edge, []).append((comp.designator or comp.primitive_id, comp.bbox_mm, comp.height_mm))

    crease_ids: dict[str, str] = {}
    crease_count = 0
    slot_count = 0
    entity_count = 0

    for edge_name, conns in edge_connectors.items():
        sx, sy, ex, ey = edge_lines_mm[edge_name]
        cid = _hex16(f"{seed_prefix}:crease:{edge_name}")
        crease_ids[edge_name] = cid
        crease_count += 1
        lines.append(
            _rec(
                {"type": "CREASE", "ticket": next_ticket(), "id": cid},
                {
                    "partitionId": None,
                    "groupId": 0,
                    "layerId": 53,
                    "locked": False,
                    "zIndex": -1,
                    "startX": round(sx * MM_TO_MIL, 2),
                    "startY": round(sy * MM_TO_MIL, 2),
                    "endX": round(ex * MM_TO_MIL, 2),
                    "endY": round(ey * MM_TO_MIL, 2),
                    "angle": 90,
                },
            )
        )
        for idx, (cdes, (bx0, by0, bx1, by1), ch_mm) in enumerate(conns):
            # 依据示例工程实测：侧壁槽口在 CREASE 外侧展开面，沿法线方向距 CREASE 的距离对应 Z 高度窗口
            z0 = max(0.3, bottom_h - 0.5)
            z1 = min(total_h - 0.5, bottom_h + ch_mm + 0.8)
            if edge_name == "left":
                rx0, rx1 = sx - z1, sx - z0
                ry0, ry1 = by0 - 0.8, by1 + 0.8
            elif edge_name == "right":
                rx0, rx1 = sx + z0, sx + z1
                ry0, ry1 = by0 - 0.8, by1 + 0.8
            elif edge_name == "bottom":
                rx0, rx1 = bx0 - 0.8, bx1 + 0.8
                ry0, ry1 = sy - z1, sy - z0
            else:
                rx0, rx1 = bx0 - 0.8, bx1 + 0.8
                ry0, ry1 = sy + z0, sy + z1
            slot_id = _hex16(f"{seed_prefix}:slot:{edge_name}:{cdes}:{idx}")
            slot_count += 1
            lines.append(
                _rec(
                    {"type": "SHELL_ENTITY", "ticket": next_ticket(), "id": slot_id},
                    {
                        "partitionId": None,
                        "groupId": 0,
                        "layerId": 53,
                        "locked": False,
                        "type": "SLOT",
                        "slotOptions": ["ENTITY", "SCREW_PILLAR", "OUTLINE"],
                        "depth": round((p.wall_thickness_mm + 2.0) * MM_TO_MIL, 2),
                        "strokeWidth": 10,
                        "path": [_rect_to_epcb2_single_cw(rx0, ry0, rx1, ry1)],
                        "refs": [cid],
                    },
                )
            )

    # 6. 底面探针导向孔挖槽 (SHELL_ENTITY SLOT, layer 55)
    if probe_plan is not None:
        for pr in probe_plan.probes:
            spec = PROBE_SPECS[pr.probe_type]
            hole_r = (spec.body_dia_mm + p.probe_guide_clearance_mm) / 2.0
            pid = _hex16(f"{seed_prefix}:probe_slot:{pr.probe_index}")
            slot_count += 1
            lines.append(
                _rec(
                    {"type": "SHELL_ENTITY", "ticket": next_ticket(), "id": pid},
                    {
                        "partitionId": None,
                        "groupId": 0,
                        "layerId": 55,
                        "locked": False,
                        "type": "SLOT",
                        "slotOptions": ["OUTLINE"],
                        "depth": round((p.tray_base_thickness_mm + 1.0) * MM_TO_MIL, 2),
                        "strokeWidth": 10,
                        "path": [_circle_to_epcb2_single_cw(pr.dut_x_mm, pr.dut_y_mm, hole_r)],
                    },
                )
            )

    # 7. 顶面安全下压凸台实体 (仅在治具模式 / 带探针规划时生成，保护壳模式保持内腔洁净)
    if probe_plan is not None or not p.enclosure_mode:
        for idx, (bx, by, bdia) in enumerate(compute_clamp_bosses(dut_ir, p)):
            eid = _hex16(f"{seed_prefix}:boss:{idx}")
            entity_count += 1
            lines.append(
                _rec(
                    {"type": "SHELL_ENTITY", "ticket": next_ticket(), "id": eid},
                    {
                        "partitionId": None,
                        "groupId": 0,
                        "layerId": 54,
                        "locked": False,
                        "type": "ENTITY",
                        "entityBelong": "UPPER_SHELLS",
                        "depth": round(max(1.0, inner_h - p.clamp_clearance_mm) * MM_TO_MIL, 2),
                        "strokeWidth": 10,
                        "path": [_circle_to_epcb2_single_cw(bx, by, bdia / 2.0)],
                    },
                )
            )

    meta = {
        "shell_id": shell_id,
        "crease_count": crease_count,
        "slot_count": slot_count,
        "entity_count": entity_count,
    }
    return lines, meta


def export_native_shell_epcb2(
    dut_ir: DutIR,
    output_path: str | Path,
    probe_plan: ProbePlan | None = None,
    params: JigParams | None = None,
    shell_type: Literal["T&B", "DRAWER"] = "T&B",
    push_direction: Literal[
        "X_AXIS_POSITIVE", "X_AXIS_NEGATIVE", "Y_AXIS_POSITIVE", "Y_AXIS_NEGATIVE"
    ] = "X_AXIS_POSITIVE",
    validate: bool = True,
    eda_cli: str | None = None,
) -> NativeShellResult:
    """导出原生 .epcb2 3D 外壳文件并可选调用 `lceda-pro format validate` 强门禁校验。"""
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    lines, meta = build_native_shell_epcb2_lines(
        dut_ir,
        probe_plan=probe_plan,
        params=params,
        shell_type=shell_type,
        push_direction=push_direction,
    )
    out_p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    validated = False
    validation_ok: bool | None = None
    validation_summary: dict[str, Any] = {}
    if validate:
        client = LcedaClient.auto_detect(eda_cli)
        val = client.format_validate(str(out_p))
        validated = True
        validation_ok = bool(val.get("ok", False))
        validation_summary = dict(val.get("summary") or {})

    return NativeShellResult(
        epcb2_path=str(out_p),
        project_name=dut_ir.project_name,
        shell_type=shell_type,
        shell_id=str(meta["shell_id"]),
        crease_count=int(meta["crease_count"]),
        slot_count=int(meta["slot_count"]),
        entity_count=int(meta["entity_count"]),
        validated=validated,
        validation_ok=validation_ok,
        validation_summary=validation_summary,
    )


def embed_native_shell_into_epcb2(
    source_epcb2_path: str | Path,
    dut_ir: DutIR,
    output_epcb2_path: str | Path,
    probe_plan: ProbePlan | None = None,
    params: JigParams | None = None,
    shell_type: Literal["T&B", "DRAWER"] = "T&B",
    push_direction: Literal[
        "X_AXIS_POSITIVE", "X_AXIS_NEGATIVE", "Y_AXIS_POSITIVE", "Y_AXIS_NEGATIVE"
    ] = "X_AXIS_POSITIVE",
    validate: bool = True,
    eda_cli: str | None = None,
) -> NativeShellResult:
    """将原生 3D 外壳 (SHELL / CREASE / SHELL_ENTITY) 直接嵌入现有完整 .epcb2 工程文件，完整保留原板器件、焊盘、走线与 3D 模型。"""
    src_p = Path(source_epcb2_path)
    out_p = Path(output_epcb2_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    raw_lines = [ln for ln in src_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    kept_lines: list[str] = []
    max_ticket = 0
    existing_layers: set[int] = set()
    last_layer_idx = -1

    for raw in raw_lines:
        body_part = raw[:-1] if raw.endswith("|") else raw
        if "||" not in body_part:
            kept_lines.append(raw)
            continue
        hdr_s, body_s = body_part.split("||", 1)
        hdr = json.loads(hdr_s)
        rec_type = hdr.get("type", "")
        t_val = hdr.get("ticket")
        if isinstance(t_val, int) and t_val > max_ticket:
            max_ticket = t_val
        if rec_type in ("SHELL", "CREASE", "SHELL_ENTITY", "SHELLCUT"):
            continue
        if rec_type == "LAYER":
            try:
                lid = int(json.loads(str(hdr.get("id", "[]")))[1])
                existing_layers.add(lid)
                if lid in (53, 54, 55):
                    body = json.loads(body_s)
                    body["use"] = True
                    body["show"] = True
                    raw = f"{hdr_s}||{json.dumps(body, ensure_ascii=False, separators=(',', ':'))}|"
            except Exception:
                pass
            last_layer_idx = len(kept_lines)
        kept_lines.append(raw)

    next_t = max_ticket + 1
    shell_layers = [
        (53, "3D_SHELL_OUTLINE", "3D Shell Outline Layer", "#38BDF8"),
        (54, "3D_SHELL_TOP", "3D Shell Top Layer", "#A78BFA"),
        (55, "3D_SHELL_BOTTOM", "3D Shell Bottom Layer", "#34D399"),
    ]
    missing_layer_lines: list[str] = []
    for lid, ltype, lname, color in shell_layers:
        if lid not in existing_layers:
            missing_layer_lines.append(
                _rec(
                    {"type": "LAYER", "ticket": next_t, "id": f'["LAYER",{lid}]'},
                    {
                        "layerId": lid,
                        "layerType": ltype,
                        "layerName": lname,
                        "use": True,
                        "show": True,
                        "locked": False,
                        "activeColor": color,
                        "activateTransparency": 1,
                        "inactiveColor": "#666666",
                        "inactiveTransparency": 0.5,
                    },
                )
            )
            next_t += 1

    if missing_layer_lines:
        insert_at = (last_layer_idx + 1) if last_layer_idx >= 0 else len(kept_lines)
        kept_lines = kept_lines[:insert_at] + missing_layer_lines + kept_lines[insert_at:]

    shell_lines, meta = build_native_shell_epcb2_lines(
        dut_ir,
        probe_plan=probe_plan,
        params=params,
        shell_type=shell_type,
        push_direction=push_direction,
    )
    if kept_lines and not kept_lines[-1].endswith("|"):
        kept_lines[-1] = kept_lines[-1] + "|"
    for ln in shell_lines:
        body_part = ln[:-1] if ln.endswith("|") else ln
        hdr_s, body_s = body_part.split("||", 1)
        hdr = json.loads(hdr_s)
        if hdr.get("type") not in ("SHELL", "CREASE", "SHELL_ENTITY"):
            continue
        hdr["ticket"] = next_t
        next_t += 1
        kept_lines.append(
            f"{json.dumps(hdr, ensure_ascii=False, separators=(',', ':'))}||{body_s}|"
        )

    out_p.write_text("\n".join(kept_lines) + "\n", encoding="utf-8", newline="\n")

    validated = False
    validation_ok: bool | None = None
    validation_summary: dict[str, Any] = {}
    if validate:
        client = LcedaClient.auto_detect(eda_cli)
        val = client.format_validate(str(out_p))
        validated = True
        validation_ok = bool(val.get("ok", False))
        validation_summary = dict(val.get("summary") or {})

    return NativeShellResult(
        epcb2_path=str(out_p),
        project_name=dut_ir.project_name,
        shell_type=shell_type,
        shell_id=str(meta["shell_id"]),
        crease_count=int(meta["crease_count"]),
        slot_count=int(meta["slot_count"]),
        entity_count=int(meta["entity_count"]),
        validated=validated,
        validation_ok=validation_ok,
        validation_summary=validation_summary,
    )


_EXPORT_3D_SHELL_JS = r"""
const fileName = ARGS.fileName || 'JigCraft_Shell';
const fileType = ARGS.fileType || 'step';
if (!eda.pcb_ManufactureData || typeof eda.pcb_ManufactureData.get3DShellFile !== 'function') {
  throw new Error('GET3D_SHELL_UNAVAILABLE: 当前客户端不支持 pcb_ManufactureData.get3DShellFile');
}
const shellFile = await eda.pcb_ManufactureData.get3DShellFile(fileName, fileType);
if (!shellFile) {
  throw new Error('GET3D_SHELL_EMPTY: 当前 PCB 未配置 3D 外壳或导出返回空');
}
const buf = await shellFile.arrayBuffer();
const bytes = new Uint8Array(buf);
let binary = '';
const chunkSize = 8192;
for (let i = 0; i < bytes.length; i += chunkSize) {
  binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
}
return {
  fileName: shellFile.name || (fileName + '.' + fileType),
  sizeBytes: bytes.length,
  base64: btoa(binary),
};
"""


def export_native_shell_3d_via_cli(
    client: LcedaClient,
    session_id: str,
    output_path: str | Path,
    file_name: str = "JigCraft_Shell",
    file_type: Literal["step", "stl", "obj"] = "step",
) -> dict[str, Any]:
    """通过运行中的 lceda-pro 会话调用 `get3DShellFile` 导出 3D 外壳 STEP/STL/OBJ 文件。"""
    raw = client.invoke(
        session_id,
        _EXPORT_3D_SHELL_JS,
        args={"fileName": file_name, "fileType": file_type},
        timeout_ms=120000,
    )
    if not isinstance(raw, dict) or not raw.get("base64"):
        raise LcedaCliError("GET3D_SHELL_FAILED", f"get3DShellFile 返回无效数据: {raw}")

    data = base64.b64decode(str(raw["base64"]))
    out_p = Path(output_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(data)
    return {
        "path": str(out_p),
        "file_type": file_type,
        "size_bytes": len(data),
    }
