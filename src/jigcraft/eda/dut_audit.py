"""DUT PCB 机械与可制造性前置审计器 (audit-dut)。

借鉴 `studio-edul/pcb-layout-skill` 与 `ChengminLi/AI-PCB-layout` 的前置确定性校验门禁：
在生成测试治具或原生 3D 保护壳前，先通过数学几何与焊盘拓扑检测：
1. 板框闭合性与有效尺寸
2. 器件封装包络重叠碰撞
3. 边缘侧插接口（Type-C / 侧拨开关）真实焊盘朝向与板边缩进
4. 机械安装定位孔完整性
"""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, Field
from shapely.geometry import Polygon as ShapelyPolygon

from jigcraft.ir.models import ComponentRecord, DutIR, PadRecord

_TOP_ENTRY_RE = re.compile(
    r"B2B[-_]?PH[-_]?K[-_]?S|PH[-_]?K[-_]?S|PIN[-_]?HEADER|HEADER|HDR|XH[-_]|VH[-_]|XT30U|XT60U|XT30[-_]?V|XT60[-_]?V",
    re.I,
)
_RIGHT_ANGLE_OVERRIDE_RE = re.compile(r"AW|RA|SIDE|HORIZONTAL|90D|PW", re.I)
_SIDE_ENTRY_RE = re.compile(
    r"TYPE[-_]?C|USB|MICRO[-_]?USB|MSK12C02|SLIDE|SW[-_]?SMD|B2B[-_]?PH[-_]?SM4|SM4[-_]?TB|SIDE|SWITCH|XT30|XT60|GH1\.25|MX1\.25|SH1\.0|JST[-_]?GH|JST[-_]?SH|CAN[-_]?BUS",
    re.I,
)
_SIDE_ENTRY_DES_RE = re.compile(r"^(?:USB|TYPE[-_]?C|USBC|MICRO[-_]?USB|HDMI)\d*$", re.I)


class AuditFinding(BaseModel):
    """单条审计发现项。"""

    severity: Literal["error", "warning", "info"]
    category: Literal[
        "board_outline",
        "component_overlap",
        "edge_connector_orientation",
        "mounting_holes",
        "component_height",
    ]
    designator: str = ""
    message: str
    details: dict[str, object] = Field(default_factory=dict)


class DutAuditReport(BaseModel):
    """DUT 机械与 DFM 前置审计报告。"""

    project_name: str
    passed: bool
    error_count: int
    warning_count: int
    findings: list[AuditFinding] = Field(default_factory=list)
    uncertain_components: list[dict[str, object]] = Field(default_factory=list)
    height_summary: dict[str, int] = Field(default_factory=dict)


def classify_connector(
    footprint: str = "", name: str = "", designator: str = ""
) -> Literal["side_entry", "top_entry_vertical", "none"]:
    """区分侧插边缘接口 (side_entry) 与顶插立式接口 (top_entry_vertical)。"""
    text = f"{footprint} {name}".strip()
    if _TOP_ENTRY_RE.search(text) and not _RIGHT_ANGLE_OVERRIDE_RE.search(text):
        return "top_entry_vertical"
    if _SIDE_ENTRY_RE.search(text):
        return "side_entry"
    if designator and _SIDE_ENTRY_DES_RE.match(designator.strip()):
        return "side_entry"
    return "none"


def infer_connector_outward_normal(
    comp: ComponentRecord, pads: list[PadRecord]
) -> tuple[float, float] | None:
    """根据器件焊盘与本体中心推导侧插接口的插口朝向单位向量。

    原理：侧插连接器（如 Type-C、MSK12C02 侧拨开关）的信号焊盘均位于朝向 PCB 内部的一侧，
    而插口/拨柄位于相反一侧（靠近器件中心或外侧固定脚）。因此由信号焊盘质心指向器件中心的向量
    即为插口朝外法线方向。
    """
    comp_pads = [p for p in pads if comp.designator and p.designator == comp.designator]
    if not comp_pads:
        return None

    # 优先取 SMD 信号焊盘（无孔且带网络或小尺寸引脚），排除外侧大固定脚
    smd_pads = [p for p in comp_pads if p.hole_diameter_mm <= 0.01]
    sig_pads = smd_pads if smd_pads else comp_pads

    # 若是像 MSK12C02 这样全 SMD 的开关（既有小信号脚又有 4 个大 GND 固定脚），
    # 排除编号为 "4" 且面积明显更大的固定脚
    if len(sig_pads) >= 5:
        areas = sorted(p.width_mm * p.height_mm for p in sig_pads)
        median_area = areas[len(areas) // 2]
        small_pins = [p for p in sig_pads if p.width_mm * p.height_mm <= median_area * 1.6]
        if small_pins:
            sig_pads = small_pins

    sig_cx = sum(p.x_mm for p in sig_pads) / len(sig_pads)
    sig_cy = sum(p.y_mm for p in sig_pads) / len(sig_pads)

    vx = comp.x_mm - sig_cx
    vy = comp.y_mm - sig_cy
    norm = math.hypot(vx, vy)
    if norm < 0.25:
        return None
    return (vx / norm, vy / norm)


def audit_dut(
    dut_ir: DutIR,
    *,
    overlap_margin_mm: float = 0.0,
    max_edge_setback_mm: float = 2.5,
) -> DutAuditReport:
    """对标准化 DutIR 执行确定性机械与 DFM 审计。"""
    findings: list[AuditFinding] = []

    # 1. 板框闭合性与尺寸
    poly = ShapelyPolygon(dut_ir.outline.points_mm)
    if not poly.is_valid or poly.area <= 1.0:
        findings.append(
            AuditFinding(
                severity="error",
                category="board_outline",
                message="PCB 板框多边形无效或面积过小",
                details={"area_mm2": round(float(poly.area), 3)},
            )
        )

    # 2. 器件包络重叠检查（按同面；跳过无关联焊盘的 2x2mm 合成占位包络）
    linked_designators = {p.designator for p in dut_ir.pads if p.designator}

    def _is_synthetic_placeholder_bbox(c: ComponentRecord) -> bool:
        b = c.bbox_mm
        if b is None:
            return True
        if c.designator and c.designator in linked_designators:
            return False
        return (
            abs((b[2] - b[0]) - 2.0) < 0.01
            and abs((b[3] - b[1]) - 2.0) < 0.01
            and abs(((b[0] + b[2]) * 0.5) - c.x_mm) < 0.02
            and abs(((b[1] + b[3]) * 0.5) - c.y_mm) < 0.02
        )

    for side in ("top", "bottom"):
        side_comps = [
            c
            for c in dut_ir.components
            if c.side == side and c.bbox_mm is not None and not _is_synthetic_placeholder_bbox(c)
        ]
        for i in range(len(side_comps)):
            c1 = side_comps[i]
            b1 = c1.bbox_mm
            assert b1 is not None
            for j in range(i + 1, len(side_comps)):
                c2 = side_comps[j]
                b2 = c2.bbox_mm
                assert b2 is not None
                if (
                    b1[0] < b2[2] + overlap_margin_mm
                    and b1[2] + overlap_margin_mm > b2[0]
                    and b1[1] < b2[3] + overlap_margin_mm
                    and b1[3] + overlap_margin_mm > b2[1]
                ):
                    ox = min(b1[2], b2[2]) - max(b1[0], b2[0])
                    oy = min(b1[3], b2[3]) - max(b1[1], b2[1])
                    if ox > 0.05 and oy > 0.05:
                        findings.append(
                            AuditFinding(
                                severity="error",
                                category="component_overlap",
                                designator=f"{c1.designator},{c2.designator}",
                                message=f"器件 {c1.designator} 与 {c2.designator} ({side}) 包络重叠 ({ox:.2f}x{oy:.2f}mm)",
                                details={"side": side, "overlap_x_mm": round(ox, 2), "overlap_y_mm": round(oy, 2)},
                            )
                        )

    # 3. 边缘侧插接口朝向与板边缩进检查
    d_min_x, d_min_y, d_max_x, d_max_y = dut_ir.outline.bbox_mm
    edge_normals = {
        "left": (-1.0, 0.0),
        "right": (1.0, 0.0),
        "bottom": (0.0, -1.0),
        "top": (0.0, 1.0),
    }
    for comp in dut_ir.components:
        kind = classify_connector(comp.footprint, comp.name, comp.designator)
        if kind != "side_entry" or comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        edge_setbacks = {
            "left": bx0 - d_min_x,
            "right": d_max_x - bx1,
            "bottom": by0 - d_min_y,
            "top": d_max_y - by1,
        }
        nearest_edge, setback = min(edge_setbacks.items(), key=lambda kv: abs(kv[1]))
        if setback > max_edge_setback_mm:
            findings.append(
                AuditFinding(
                    severity="error",
                    category="edge_connector_orientation",
                    designator=comp.designator,
                    message=(
                        f"侧插接口 {comp.designator} ({comp.footprint}) 缩进板内过深 "
                        f"({setback:.2f}mm > {max_edge_setback_mm:.1f}mm)，外壳无法贴合开孔"
                    ),
                    details={"nearest_edge": nearest_edge, "setback_mm": round(setback, 2)},
                )
            )
        normal = infer_connector_outward_normal(comp, dut_ir.pads)
        if normal is not None:
            enx, eny = edge_normals[nearest_edge]
            dot = normal[0] * enx + normal[1] * eny
            if dot < 0.5:
                findings.append(
                    AuditFinding(
                        severity="error",
                        category="edge_connector_orientation",
                        designator=comp.designator,
                        message=(
                            f"侧插接口 {comp.designator} ({comp.footprint}) 旋转朝向错误："
                            f"最近板边为 {nearest_edge}，但插口朝向向量为 ({normal[0]:.2f}, {normal[1]:.2f})"
                        ),
                        details={
                            "nearest_edge": nearest_edge,
                            "rotation_deg": comp.rotation_deg,
                            "outward_normal": [round(normal[0], 3), round(normal[1], 3)],
                            "dot": round(dot, 3),
                        },
                    )
                )

    # 4. 机械安装孔检查
    if len(dut_ir.mounting_holes) == 0:
        findings.append(
            AuditFinding(
                severity="warning",
                category="mounting_holes",
                message="PCB 未检测到机械定位孔，保护壳/治具螺柱无法定位限位",
            )
        )

    height_summary = {
        "total": len(dut_ir.components),
        "measured": 0,
        "catalog_or_lcsc": 0,
        "estimated": 0,
        "fallback": 0,
        "tht_protrusion_count": 0,
    }
    fallback_designators: list[str] = []
    uncertain_components: list[dict[str, object]] = []
    for comp in dut_ir.components:
        src = comp.height_source
        if src in {"model_3d", "user_override"}:
            height_summary["measured"] += 1
        elif src in {"catalog", "lcsc_property", "model_title"}:
            height_summary["catalog_or_lcsc"] += 1
        elif src in {"package_dim", "package_table"}:
            height_summary["estimated"] += 1
        else:
            height_summary["fallback"] += 1
            if comp.designator:
                fallback_designators.append(comp.designator)
        if comp.through_protrusion_mm > 0.05:
            height_summary["tht_protrusion_count"] += 1

        if src == "default_fallback" or comp.semantic_role in {
            "header",
            "shield",
            "fpc",
            "led",
        } or comp.through_protrusion_mm > 0.05:
            risk_level = (
                "high"
                if (src == "default_fallback" or comp.semantic_role in {"header", "connector", "shield", "power"})
                else "medium"
            )
            uncertain_components.append(
                {
                    "designator": comp.designator,
                    "name": comp.name,
                    "footprint": comp.footprint,
                    "supplier_id": comp.supplier_id,
                    "side": comp.side,
                    "height_mm": round(float(comp.height_mm), 2),
                    "height_source": src,
                    "through_protrusion_mm": round(float(comp.through_protrusion_mm), 2),
                    "through_protrusion_source": comp.through_protrusion_source,
                    "semantic_role": comp.semantic_role,
                    "keepout_action": comp.keepout_action,
                    "risk_level": risk_level,
                }
            )

    if fallback_designators:
        sample = ", ".join(fallback_designators[:6])
        more = f" 等 {len(fallback_designators)} 颗" if len(fallback_designators) > 6 else ""
        findings.append(
            AuditFinding(
                severity="warning",
                category="component_height",
                message=f"有 {len(fallback_designators)} 颗器件缺少实测/封装层高（{sample}{more}），建议点击「同步 3D 实测层高」或在下方覆写并记入本地器件库",
                details={"fallback_count": len(fallback_designators), "designators": fallback_designators[:12]},
            )
        )

    error_count = sum(1 for f in findings if f.severity == "error")
    warning_count = sum(1 for f in findings if f.severity == "warning")
    return DutAuditReport(
        project_name=dut_ir.project_name,
        passed=(error_count == 0),
        error_count=error_count,
        warning_count=warning_count,
        findings=findings,
        uncertain_components=uncertain_components,
        height_summary=height_summary,
    )
