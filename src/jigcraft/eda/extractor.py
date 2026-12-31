"""嘉立创EDA 工程几何与网表抽取器（支持 live CLI 与离线 .eprj3 / .epcb2 双源接入）。"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import zipfile
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Polygon as ShapelyPolygon
from shapely.geometry.polygon import orient
from shapely.ops import polygonize, unary_union

from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.ir.models import (
    BoardOutline,
    ComponentOverride,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
    ViaRecord,
)

MIL_TO_MM = 0.0254

# 常见封装高度查询表 (mm)，用于无 3D 模型与无显式尺寸参数时的确定性回退估算
# 注意：弯针/卧贴正则须排在直针规则之前
PACKAGE_HEIGHT_TABLE_MM: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"TYPE[-_]?C|USB[-_]?C", re.I), 3.26),
    (re.compile(r"USB[-_]?A", re.I), 7.00),
    (re.compile(r"RJ45", re.I), 13.50),
    (re.compile(r"DC[-_]?JACK|DC005", re.I), 11.00),
    (re.compile(r"XT60", re.I), 8.20),
    (re.compile(r"PH2\.0|JST[-_]?PH|XH2\.54|B\d+B[-_]?PH|PH[-_]?K[-_]?S", re.I), 6.00),
    (re.compile(r"FPC|FFC", re.I), 2.20),
    (re.compile(r"TF|MICROSD|SD[-_]?CARD", re.I), 1.90),
    (re.compile(r"CR2032|BAT[-_]?HOLDER", re.I), 4.20),
    (re.compile(r"OLED|LCD|TFT", re.I), 2.50),
    (re.compile(r"BUZZER", re.I), 5.50),
    (re.compile(r"RELAY", re.I), 12.50),
    (re.compile(r"POT|TRIMPOT|RV09", re.I), 10.00),
    (re.compile(r"SHIELD|RF[-_]?CAN", re.I), 3.20),
    (re.compile(r"MSK12C02|SW[-_]?SLIDE|SLIDE[-_]?SW", re.I), 1.60),
    (re.compile(r"TACT|SW[-_]?PUSH|TS-1187", re.I), 4.30),
    (re.compile(r"(?:HDR|HEADER|PIN[-_]?2\.54|2\.54[-_]?1X).*(?:RA|90D|BEND|HORIZONTAL|ANGLE)", re.I), 3.50),
    (re.compile(r"HDR|HEADER|PIN[-_]?2\.54|2\.54[-_]?1X|2\.54[-_]?2X", re.I), 8.50),
    (re.compile(r"ELEC|ECAP|CAP[-_]?AL|CP[-_]?ELEC", re.I), 8.00),
    (re.compile(r"ESP32[-_]?WROOM|ESP[-_]?12", re.I), 3.30),
    (re.compile(r"TO[-_]?220", re.I), 9.50),
    (re.compile(r"TO[-_]?263|D2PAK", re.I), 4.50),
    (re.compile(r"TO[-_]?252|DPAK", re.I), 2.30),
    (re.compile(r"TO[-_]?92", re.I), 4.80),
    (re.compile(r"DIP[-_]?\d+", re.I), 4.50),
    (re.compile(r"BGA", re.I), 1.20),
    (re.compile(r"SOP[-_]?8|SOIC[-_]?8", re.I), 1.75),
    (re.compile(r"SOP[-_]?16|SOIC[-_]?16", re.I), 1.75),
    (re.compile(r"TSSOP|SSOP|MSOP", re.I), 1.15),
    (re.compile(r"QFN|DFN", re.I), 0.90),
    (re.compile(r"QFP|LQFP", re.I), 1.60),
    (re.compile(r"SOT[-_]?23[-_]?6|SOT23[-_]?6", re.I), 1.45),
    (re.compile(r"SOT[-_]?23", re.I), 1.15),
    (re.compile(r"SOT[-_]?223", re.I), 1.80),
    (re.compile(r"HC[-_]?49", re.I), 3.50),
    (re.compile(r"OSC[-_]?3225|3225", re.I), 0.90),
    (re.compile(r"5032", re.I), 1.10),
    (re.compile(r"LED[-_]?0805|0805", re.I), 1.10),
    (re.compile(r"LED[-_]?0603|0603", re.I), 0.85),
    (re.compile(r"LED", re.I), 1.00),
    (re.compile(r"0201", re.I), 0.35),
    (re.compile(r"0402", re.I), 0.55),
    (re.compile(r"1210", re.I), 1.60),
    (re.compile(r"1206", re.I), 1.25),
    (re.compile(r"SMC", re.I), 2.60),
    (re.compile(r"SOD[-_]?123|SMA|SMB", re.I), 2.20),
    (re.compile(r"BNC|SMA[-_]?TH", re.I), 10.00),
]

DEFAULT_COMPONENT_HEIGHT_MM = 2.00
DEFAULT_THT_PROTRUSION_MM = 1.80

_HEX_UUID_RE = re.compile(r"^[0-9a-fA-F]{16}(?:[0-9a-fA-F]{16})?$")
_DIM_MM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(mm|cm|mil)?", re.I)
_TITLE_H_RE = re.compile(r"[-_]H(\d+(?:\.\d+)?)(?=$|[^0-9.])", re.I)
_LXWXH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)")
_CAP_DXH_RE = re.compile(r"CAP[-_]?AE[-_]?D?(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)", re.I)
_SMD_MOUNT_RE = re.compile(r"smd|smt|卧贴|贴片|表贴", re.I)


def _is_hex_uuid(val: str) -> bool:
    return bool(_HEX_UUID_RE.match((val or "").strip()))


def parse_dimension_mm(val: Any) -> float | None:
    """将属性字符串（如 '6mm' / '2.54 mm' / '6.0±0.2mm' / '10.5'）解析为 mm 数值。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return round(num, 3) if 0.05 < num <= 120.0 else None
    s = str(val).strip()
    if not s or s in {"-", "—", "N/A", "none"}:
        return None
    m = _DIM_MM_RE.search(s)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "mm").lower()
    if unit == "cm":
        num *= 10.0
    elif unit == "mil":
        num *= MIL_TO_MM
    if not (0.05 < num <= 120.0):
        return None
    return round(num, 3)


def _extract_title_height_mm(text: str) -> float | None:
    if not text:
        return None
    m = _TITLE_H_RE.search(text)
    if m:
        v = float(m.group(1))
        if 0.05 < v <= 120.0:
            return round(v, 3)
    return None


def extract_height_from_other_property(
    other_prop: dict[str, Any] | None,
    *,
    model_3d_title: str = "",
    board_thickness_mm: float = 1.6,
    is_tht: bool = False,
) -> tuple[float | None, str, float, str]:
    """从嘉立创EDA/立创商城 `otherProperty` 与 `3D Model Title` 提取精确层高与穿板伸出量。

    返回 (height_mm, height_source, through_protrusion_mm, through_protrusion_source)。
    """
    props: dict[str, Any] = other_prop if isinstance(other_prop, dict) else {}
    lower_map = {str(k).strip().lower(): v for k, v in props.items()}

    height_mm: float | None = None
    h_source = ""
    protrusion_mm = 0.0
    p_source = "none"

    # 1) 排针/排母：配合针长度 + 塑高 = 板面总高度
    mating_raw = (
        lower_map.get("length of mating pin")
        or lower_map.get("配合针长度")
        or lower_map.get("mating pin length")
    )
    insul_raw = (
        lower_map.get("insulation height")
        or lower_map.get("塑高")
        or lower_map.get("plastic height")
    )
    mating_mm = parse_dimension_mm(mating_raw)
    insul_mm = parse_dimension_mm(insul_raw)
    if mating_mm is not None and insul_mm is not None and (mating_mm + insul_mm) <= 120.0:
        height_mm = round(mating_mm + insul_mm, 3)
        h_source = "lcsc_property"

    # 2) 直接高度属性字段
    if height_mm is None:
        direct_keys = (
            "z-height of the board",
            "component height",
            "body height",
            "package height",
            "height",
            "板面高度",
            "本体高度",
            "总高",
            "高度",
            "塑高",
        )
        for dk in direct_keys:
            if dk in lower_map:
                dv = parse_dimension_mm(lower_map[dk])
                if dv is not None:
                    height_mm = dv
                    h_source = "lcsc_property"
                    break

    # 3) 通孔端接针长度 -> 背面穿板伸出量
    end_pin_raw = (
        lower_map.get("length of end connection pin")
        or lower_map.get("端接针长度")
        or lower_map.get("引脚长度")
    )
    end_pin_mm = parse_dimension_mm(end_pin_raw)
    if end_pin_mm is not None:
        protrusion_mm = round(max(0.0, end_pin_mm - board_thickness_mm), 3)
        p_source = "lcsc_property"

    # 4) 3D Model Transform Z 偏移（第 9 项, mil）识别穿板/沉板
    transform_raw = props.get("3D Model Transform") or lower_map.get("3d model transform")
    if isinstance(transform_raw, str) and "," in transform_raw:
        parts = [pt.strip() for pt in transform_raw.split(",")]
        if len(parts) >= 9:
            try:
                z_mil = float(parts[8])
                if z_mil < -10.0:
                    z_down_mm = abs(z_mil) * MIL_TO_MM
                    if z_down_mm > board_thickness_mm + 0.1 and protrusion_mm == 0.0:
                        protrusion_mm = round(z_down_mm - board_thickness_mm, 3)
                        p_source = "transform_z"
            except ValueError:
                pass

    # 5) 3D Model Title 中的标准 Hxx 尺寸（如 C0805_L2.0-W1.3-H1.3）
    if height_mm is None:
        title_probe = str(model_3d_title or props.get("3D Model Title") or lower_map.get("3d model title") or "")
        th = _extract_title_height_mm(title_probe)
        if th is not None:
            height_mm = th
            h_source = "model_title"

    # 若属性中显式标明是 SMD/卧贴 且没有真实端接针长度，不把单纯的 transform_z 误判为 THT
    mount_type = str(lower_map.get("mounting type") or "")
    if p_source == "transform_z" and mount_type and _SMD_MOUNT_RE.search(mount_type) and not is_tht:
        protrusion_mm = 0.0
        p_source = "none"

    return height_mm, h_source, protrusion_mm, p_source

_RIGHT_ANGLE_RE = re.compile(
    r"(?:^|[^A-Z0-9])(RA|90D|R/A|BEND|HORIZONTAL|ANGLE)(?:[^A-Z0-9]|$)|卧贴|弯针|侧插",
    re.I,
)
_ROLE_LED_RE = re.compile(r"\bLED\b|WS2812|NEOPIXEL|SK6812", re.I)
_ROLE_FPC_RE = re.compile(r"FPC|FFC", re.I)
_ROLE_SHIELD_RE = re.compile(r"SHIELD|RF[-_]?CAN|ESP32[-_]?WROOM", re.I)
_ROLE_HEADER_RE = re.compile(
    r"HDR|HEADER|PIN[-_]?HEADER|FEMALE[-_]?HEADER|SOCKET[-_]?HEADER|"
    r"PIN[-_]?2\.54|2\.54[-_]?1X|2\.54[-_]?2X|1\.27[-_]?[12]X|2\.0[-_]?[12]X|"
    r"B2B[-_]?PH[-_]?K[-_]?S|PH[-_]?2\.0|PH[-_]?[2-9]A|XH[-_]?2\.54|XH[-_]?[2-9]A|"
    r"VH[-_]?3\.96|KF2510|KF301|JST[-_]?PH|JST[-_]?XH|SWD|ISP|JTAG|"
    r"排针|排母|插针|插座",
    re.I,
)
_ROLE_POWER_RE = re.compile(r"MCU|STM32|ESP32|RP2040|PMIC|LDO|DC[-_]?DC|BUCK|BOOST|MOSFET|REGULATOR|AMS1117|LM2596", re.I)
_ROLE_CONN_RE = re.compile(r"TYPE[-_]?C|USB|HDMI|JST|PH2\.0|XH2\.54|BNC|JACK|CONN", re.I)


def classify_component_semantic_role(footprint: str, name: str = "", designator: str = "") -> str:
    """根据封装、名称与位号识别器件机械语义角色。"""
    probe = f"{footprint} {name}".strip()
    des = (designator or "").strip().upper()
    if _ROLE_FPC_RE.search(probe) or des.startswith("FPC"):
        return "fpc"
    if _ROLE_SHIELD_RE.search(probe):
        return "shield"
    if _ROLE_HEADER_RE.search(probe) and not _RIGHT_ANGLE_RE.search(probe):
        return "header"
    if _ROLE_LED_RE.search(probe) or re.match(r"^(?:LED|D)\d*$", des) and "DIODE" not in probe.upper() and "SOD" not in probe.upper() and "SMA" not in probe.upper():
        return "led"
    if _ROLE_POWER_RE.search(probe):
        return "power"
    if _ROLE_CONN_RE.search(probe) or re.match(r"^(?:USB|TYPE[-_]?C|J)\d*$", des):
        return "connector"
    return "generic"


def default_keepout_action_for_role(role: str) -> str:
    if role == "fpc":
        return "side_slot"
    if role == "header":
        return "top_cutout"
    if role == "shield":
        return "no_snap"
    return "avoid"


def apply_component_overrides(
    dut_ir: DutIR,
    overrides: list[ComponentOverride | dict[str, Any]] | None,
) -> int:
    """将用户覆写的器件高度与避让策略应用到 DutIR，返回命中的器件数。"""
    if not overrides:
        return 0
    ov_map: dict[str, ComponentOverride] = {}
    for raw in overrides:
        ov = raw if isinstance(raw, ComponentOverride) else ComponentOverride.model_validate(raw)
        ov_map[ov.designator.strip().upper()] = ov
    updated = 0
    for comp in dut_ir.components:
        key = (comp.designator or "").strip().upper()
        if not key or key not in ov_map:
            continue
        ov = ov_map[key]
        if ov.height_mm is not None:
            comp.height_mm = round(float(ov.height_mm), 3)
            comp.height_source = "user_override"
        if ov.through_protrusion_mm is not None:
            comp.through_protrusion_mm = round(max(0.0, float(ov.through_protrusion_mm)), 3)
            comp.through_protrusion_source = "user_override"
        comp.keepout_action = ov.keepout_action
        if ov.semantic_override != "auto":
            comp.semantic_override = ov.semantic_override
        updated += 1
    return updated


def estimate_package_height_mm(
    footprint: str,
    name: str = "",
    model_3d_title: str = "",
) -> tuple[float, str]:
    """根据封装名/器件名/3D 标题解析尺寸参数或查找内置高度表，返回 (height_mm, height_source)。"""
    probe = f"{footprint} {name} {model_3d_title}".strip()

    # 1) 显式 -Hxx / _Hxx 高度参数（如 IND-SMD_L6.0-W6.0-H4.5, CAP-AE_D8.0-H10.5）
    h_explicit = _extract_title_height_mm(probe)
    if h_explicit is not None:
        return h_explicit, "package_dim"

    # 2) LxWxH 三维尺寸（如 SW-TH_6x6x7.5）
    m_lwh = _LXWXH_RE.search(probe)
    if m_lwh:
        h_val = float(m_lwh.group(3))
        if 0.2 <= h_val <= 80.0:
            return round(h_val, 3), "package_dim"

    # 3) 电解电容 DxH（如 CAP-AE-8x10）
    m_dxh = _CAP_DXH_RE.search(probe)
    if m_dxh:
        h_val = float(m_dxh.group(2))
        if 1.0 <= h_val <= 80.0:
            return round(h_val, 3), "package_dim"

    # 4) 静态封装查询表
    for pat, height in PACKAGE_HEIGHT_TABLE_MM:
        if pat.search(probe):
            return height, "package_table"
    return DEFAULT_COMPONENT_HEIGHT_MM, "default_fallback"


def _rotate_pt(x: float, y: float, cx: float, cy: float, angle_deg: float) -> tuple[float, float]:
    if abs(angle_deg) < 1e-6:
        return (x, y)
    rad = math.radians(angle_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    dx, dy = x - cx, y - cy
    return (round(cx + dx * ca - dy * sa, 4), round(cy + dx * sa + dy * ca, 4))


def _sample_rounded_rect_mm(
    x_mil: float,
    y_mil: float,
    w_mil: float,
    h_mil: float,
    radius_mil: float = 0.0,
    arc_steps: int = 8,
    rotation_deg: float = 0.0,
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
        pts = [(x0, y_bot), (x1, y_bot), (x1, y_top), (x0, y_top)]
    else:
        pts = []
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

    if abs(rotation_deg) >= 1e-6:
        pts = [_rotate_pt(px, py, x0, y_top, rotation_deg) for px, py in pts]
        poly = orient(ShapelyPolygon(pts), sign=1.0)
        pts = [(round(float(px), 4), round(float(py), 4)) for px, py in list(poly.exterior.coords)[:-1]]
    return pts


def _arc_points_mm(
    x0_mm: float,
    y0_mm: float,
    x1_mm: float,
    y1_mm: float,
    angle_deg: float,
    steps: int | None = None,
    max_chord_err_mm: float = 0.1,
) -> list[tuple[float, float]]:
    """根据起终点与圆心角离散圆弧为 mm 点列（自适应弦高误差 <= 0.1mm）。"""
    dx = x1_mm - x0_mm
    dy = y1_mm - y0_mm
    chord = math.hypot(dx, dy)
    if chord < 1e-5 or abs(angle_deg) < 1e-3 or abs(angle_deg) >= 359.9:
        return [(x0_mm, y0_mm), (x1_mm, y1_mm)]
    rad = math.radians(angle_deg)
    half_sin = math.sin(abs(rad) * 0.5)
    if abs(half_sin) < 1e-6:
        return [(x0_mm, y0_mm), (x1_mm, y1_mm)]
    radius = chord / (2.0 * half_sin)
    if steps is None:
        if radius > max_chord_err_mm:
            cos_arg = max(-1.0, min(1.0, 1.0 - max_chord_err_mm / radius))
            max_step_rad = max(1e-3, 2.0 * math.acos(cos_arg))
            steps = int(math.ceil(abs(rad) / max_step_rad))
        else:
            steps = 8
        steps = max(8, min(128, steps))
    dist_mid = math.sqrt(max(0.0, radius * radius - (chord * 0.5) ** 2))
    mx, my = (x0_mm + x1_mm) * 0.5, (y0_mm + y1_mm) * 0.5
    nx, ny = -dy / chord, dx / chord
    sign = 1.0 if rad > 0 else -1.0
    if abs(rad) > math.pi:
        sign = -sign
    cx = mx + sign * dist_mid * nx
    cy = my + sign * dist_mid * ny
    a0 = math.atan2(y0_mm - cy, x0_mm - cx)
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        a = a0 + rad * (i / steps)
        pts.append((round(cx + radius * math.cos(a), 4), round(cy + radius * math.sin(a), 4)))
    return pts


def _stitch_outline_segments_mm(segments: list[list[tuple[float, float]]]) -> list[tuple[float, float]]:
    """将多条离散板框线段/圆弧缝合为最大闭合多边形（CCW mm）。"""
    lines = [LineString(seg) for seg in segments if len(seg) >= 2]
    if not lines:
        return []

    best_ring: list[tuple[float, float]] = []
    best_area = 0.0

    merged = unary_union(lines)
    polys = list(polygonize(merged))
    if polys:
        best = orient(max(polys, key=lambda p: p.area), sign=1.0)
        best_area = float(best.area)
        best_ring = [(round(float(x), 4), round(float(y), 4)) for x, y in list(best.exterior.coords)[:-1]]

    # 人工绘制或带独立槽孔的板框常有 0.02~0.25mm 微小端点缝隙：按最长线段优先 + 双端贪心串联缝合，取最大面积闭合环
    remaining = sorted(
        [list(seg) for seg in segments if len(seg) >= 2],
        key=lambda s: LineString(s).length,
        reverse=True,
    )
    while remaining:
        chain = remaining.pop(0)
        reversed_head = False
        while True:
            tail = chain[-1]
            best_idx = -1
            best_rev = False
            best_d = 0.25  # 0.25mm 捕捉容差
            for idx, seg in enumerate(remaining):
                d_start = math.hypot(seg[0][0] - tail[0], seg[0][1] - tail[1])
                d_end = math.hypot(seg[-1][0] - tail[0], seg[-1][1] - tail[1])
                if d_start < best_d:
                    best_d, best_idx, best_rev = d_start, idx, False
                if d_end < best_d:
                    best_d, best_idx, best_rev = d_end, idx, True
            if best_idx < 0:
                if not reversed_head:
                    chain.reverse()
                    reversed_head = True
                    continue
                break
            nxt = remaining.pop(best_idx)
            if best_rev:
                nxt.reverse()
            chain.extend(nxt[1:])
            if math.hypot(chain[-1][0] - chain[0][0], chain[-1][1] - chain[0][1]) < 0.25 and len(chain) >= 4:
                poly = ShapelyPolygon(chain[:-1])
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if poly.area > best_area:
                    best_area = float(poly.area)
                    ccw = orient(poly, sign=1.0)
                    best_ring = [(round(float(x), 4), round(float(y), 4)) for x, y in list(ccw.exterior.coords)[:-1]]
                break
    return best_ring


def _parse_poly_segments_mm(poly_raw: Any) -> list[list[tuple[float, float]]]:
    """将 POLY 路径数组解析为线段点列（支持 L / ARC / CARC）。"""
    if not isinstance(poly_raw, list) or len(poly_raw) < 4:
        return []
    if isinstance(poly_raw[0], str) and poly_raw[0] in ("R", "CIRCLE"):
        return []
    segs: list[list[tuple[float, float]]] = []
    i = 0
    cur_pt: tuple[float, float] | None = None
    while i < len(poly_raw):
        item = poly_raw[i]
        if isinstance(item, (int, float)) and i + 1 < len(poly_raw) and isinstance(poly_raw[i + 1], (int, float)):
            pt = (round(float(item) * MIL_TO_MM, 4), round(float(poly_raw[i + 1]) * MIL_TO_MM, 4))
            if cur_pt is not None:
                segs.append([cur_pt, pt])
            cur_pt = pt
            i += 2
        elif isinstance(item, str) and item.upper() == "L":
            i += 1
        elif isinstance(item, str) and item.upper() in ("ARC", "CARC"):
            # 格式: [x0, y0, "ARC"/"CARC", angle, x1, y1]
            if (
                cur_pt is not None
                and i + 3 < len(poly_raw)
                and isinstance(poly_raw[i + 1], (int, float))
                and isinstance(poly_raw[i + 2], (int, float))
                and isinstance(poly_raw[i + 3], (int, float))
            ):
                ang = float(poly_raw[i + 1])
                nxt = (round(float(poly_raw[i + 2]) * MIL_TO_MM, 4), round(float(poly_raw[i + 3]) * MIL_TO_MM, 4))
                segs.append(_arc_points_mm(cur_pt[0], cur_pt[1], nxt[0], nxt[1], ang))
                cur_pt = nxt
                i += 4
            else:
                i += 1
        else:
            i += 1
    return segs


def _parse_polygon_to_points_mm(poly_raw: Any) -> list[tuple[float, float]]:
    """解析 EasyEDA 多边形数据源为 mm 坐标点列。"""
    if not poly_raw:
        return []
    if isinstance(poly_raw, list) and len(poly_raw) >= 5 and poly_raw[0] == "R":
        x = float(poly_raw[1])
        y = float(poly_raw[2])
        w = float(poly_raw[3])
        h = float(poly_raw[4])
        rot = float(poly_raw[5]) if len(poly_raw) > 5 and poly_raw[5] is not None else 0.0
        r = float(poly_raw[6]) if len(poly_raw) > 6 and poly_raw[6] is not None else 0.0
        return _sample_rounded_rect_mm(x, y, w, h, r, rotation_deg=rot)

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
                # 跳过命令符 'L'；'CARC'/'ARC' 后紧跟一个角度值，需跳过该角度再读取终点 (x, y)
                nums.clear()
                if item.upper() in ("CARC", "ARC") and i + 1 < len(poly_raw) and isinstance(poly_raw[i + 1], (int, float)):
                    i += 2
                else:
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

    # 1. 板框（支持外环 + 内部镂空/槽孔 cutouts_mm）
    outlines_raw = raw.get("outlines") or []
    candidate_loops: list[tuple[float, list[tuple[float, float]], list[Any] | None]] = []
    for item in outlines_raw:
        pts = _parse_polygon_to_points_mm(item)
        if len(pts) >= 3:
            try:
                sp = ShapelyPolygon(pts)
                if not sp.is_valid:
                    sp = sp.buffer(0)
                area = float(sp.area) if sp.area > 0 else 0.0
            except Exception:
                min_x, min_y, max_x, max_y = _compute_bbox(pts)
                area = (max_x - min_x) * (max_y - min_y)
            if area > 0.1:
                candidate_loops.append((area, pts, item if isinstance(item, list) else None))

    best_pts: list[tuple[float, float]] = []
    best_raw: list[Any] | None = None
    cutouts_mm: list[list[tuple[float, float]]] = []
    if candidate_loops:
        candidate_loops.sort(key=lambda t: t[0], reverse=True)
        _, best_pts, best_raw = candidate_loops[0]
        outer_poly = ShapelyPolygon(best_pts)
        if not outer_poly.is_valid:
            outer_poly = outer_poly.buffer(0)
        outer_poly = orient(outer_poly, sign=1.0)
        best_pts = [(round(float(x), 4), round(float(y), 4)) for x, y in list(outer_poly.exterior.coords)[:-1]]
        for _, h_pts, _ in candidate_loops[1:]:
            try:
                hp = ShapelyPolygon(h_pts)
                if not hp.is_valid:
                    hp = hp.buffer(0)
                if hp.area > 0.25 and outer_poly.contains(hp.representative_point()):
                    cw = orient(hp, sign=-1.0)
                    cutouts_mm.append(
                        [(round(float(x), 4), round(float(y), 4)) for x, y in list(cw.exterior.coords)[:-1]]
                    )
            except Exception:
                continue

    if len(best_pts) < 3 and outlines_raw:
        open_segs = [pts for item in outlines_raw if len(pts := _parse_polygon_to_points_mm(item)) >= 2]
        if open_segs:
            stitched = _stitch_outline_segments_mm(open_segs)
            if len(stitched) >= 3:
                best_pts = stitched

    # 同时兼容显式 cutouts_mm / cutouts 字段
    for raw_hole in raw.get("cutouts_mm") or []:
        if isinstance(raw_hole, list) and len(raw_hole) >= 3:
            try:
                hole_pts = [(round(float(p[0]), 4), round(float(p[1]), 4)) for p in raw_hole]
                cutouts_mm.append(hole_pts)
            except Exception:
                continue
    for raw_hole in raw.get("cutouts") or []:
        h_pts = _parse_polygon_to_points_mm(raw_hole)
        if len(h_pts) >= 3:
            try:
                hp = orient(ShapelyPolygon(h_pts).buffer(0), sign=-1.0)
                if hp.area > 0.25:
                    cutouts_mm.append(
                        [(round(float(x), 4), round(float(y), 4)) for x, y in list(hp.exterior.coords)[:-1]]
                    )
            except Exception:
                continue

    if len(best_pts) < 3:
        raise LcedaCliError("OUTLINE_NOT_FOUND", "未在板框层 (Layer 11) 提取到有效闭合板框轮廓。")

    bbox = _compute_bbox(best_pts)
    outline = BoardOutline(
        points_mm=best_pts,
        cutouts_mm=cutouts_mm,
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

    # 4. 器件与高度估计（结合 otherProperty / 3D Model Title / 封装尺寸参数 / 通孔穿板脚）
    comp_has_tht: dict[str, bool] = {}
    for p in raw.get("pads") or []:
        cid_p = str(p.get("componentId") or "")
        if not cid_p:
            continue
        hole_raw = p.get("hole")
        h_dia_mil = 0.0
        if isinstance(hole_raw, list) and len(hole_raw) >= 2 and isinstance(hole_raw[1], (int, float)):
            h_dia_mil = float(hole_raw[1])
        elif isinstance(hole_raw, dict):
            h_dia_mil = float(hole_raw.get("holeWidth") or hole_raw.get("diameter") or 0.0)
        h_dia_mm = abs(h_dia_mil) * MIL_TO_MM
        pad_plated = bool(p.get("metallization", True))
        if h_dia_mm >= 0.35 and pad_plated and h_dia_mm < 2.2:
            comp_has_tht[cid_p] = True

    components: list[ComponentRecord] = []
    for c in raw.get("components") or []:
        cid = str(c.get("primitiveId") or "")
        layer_id = int(c.get("layer", 1))
        side = "bottom" if layer_id == 2 else "top"
        cx = round(float(c.get("x", 0.0)) * MIL_TO_MM, 4)
        cy = round(float(c.get("y", 0.0)) * MIL_TO_MM, 4)
        fp = str(c.get("footprint") or "")
        name = str(c.get("name") or "")
        other_prop = c.get("otherProperty") if isinstance(c.get("otherProperty"), dict) else {}
        model_3d_title = str(c.get("model3DTitle") or other_prop.get("3D Model Title") or "")
        has_3d = bool(c.get("model3D"))
        is_tht = bool(comp_has_tht.get(cid, False))

        prop_h, prop_h_src, prot_mm, prot_src = extract_height_from_other_property(
            other_prop,
            model_3d_title=model_3d_title,
            board_thickness_mm=float(outline.thickness_mm),
            is_tht=is_tht,
        )
        if prop_h is not None:
            height_mm, h_src = prop_h, prop_h_src
        else:
            height_mm, h_src = estimate_package_height_mm(fp, name, model_3d_title)

        mount_type_str = str(other_prop.get("Mounting Type") or other_prop.get("安装方式") or "")
        if prot_mm <= 0.0 and is_tht and not (mount_type_str and _SMD_MOUNT_RE.search(mount_type_str)):
            prot_mm = DEFAULT_THT_PROTRUSION_MM
            prot_src = "tht_default"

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

        des_str = str(c.get("designator") or "")
        role = classify_component_semantic_role(fp, name, des_str)
        keepout_action = default_keepout_action_for_role(role)
        components.append(
            ComponentRecord(
                primitive_id=cid,
                designator=des_str,
                name=name,
                footprint=fp,
                side=side,  # type: ignore[arg-type]
                x_mm=cx,
                y_mm=cy,
                rotation_deg=float(c.get("rotation", 0.0)),
                bbox_mm=comp_bbox,
                height_mm=height_mm,
                height_source=h_src,  # type: ignore[arg-type]
                through_protrusion_mm=prot_mm,
                through_protrusion_source=prot_src,  # type: ignore[arg-type]
                model_3d_title=model_3d_title,
                semantic_role=role,  # type: ignore[arg-type]
                keepout_action=keepout_action,  # type: ignore[arg-type]
                has_3d_model=has_3d,
                supplier_id=str(c.get("supplierId") or other_prop.get("Supplier Part") or ""),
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
  const model3DTitle = (model3D && typeof model3D === 'object' && model3D.name) ? String(model3D.name) : '';
  let rawOther = null;
  try {
    rawOther = c.getState_OtherProperty ? c.getState_OtherProperty() : null;
  } catch (_) {}
  const otherProperty = {};
  if (rawOther && typeof rawOther === 'object') {
    for (const k of [
      '3D Model Title', '3D Model Transform', 'Supplier Footprint', 'Supplier Part',
      'Z-Height of the Board', 'Height', 'Component Height', 'Body Height', 'Package Height',
      'Length of Mating Pin', 'Insulation Height', 'Length of End Connection Pin',
      'Mounting Type', 'Center Height', 'Length',
    ]) {
      if (rawOther[k] !== undefined && rawOther[k] !== null && String(rawOther[k]).trim() !== '') {
        otherProperty[k] = String(rawOther[k]);
      }
    }
  }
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
    model3DTitle,
    otherProperty,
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

// 5. 可选提取 3D OBJ 模型用于精确元件高度提取（兼容 JLCEDA V4 application/zip 包）
const warnings = [];
let obj3DText = '';
let obj3DZipBase64 = '';
if (ARGS.fetch3DHeights && eda.pcb_ManufactureData && typeof eda.pcb_ManufactureData.get3DFile === 'function') {
  try {
    const objFile = await eda.pcb_ManufactureData.get3DFile(
      'jigcraft_3d',
      'obj',
      ['Component Model'],
      'Parts',
      true
    );
    if (objFile) {
      const ab = await objFile.arrayBuffer();
      const u8 = new Uint8Array(ab);
      if (u8.length > 12 * 1024 * 1024) {
        warnings.push('GET3D_SKIPPED_TOO_LARGE: 3D OBJ 超过 12MB 限制，回退至属性/封装高度解析');
      } else if (u8.length >= 2 && u8[0] === 0x50 && u8[1] === 0x4b) {
        let bin = '';
        const chunk = 0x8000;
        for (let i = 0; i < u8.length; i += chunk) {
          bin += String.fromCharCode.apply(null, u8.subarray(i, i + chunk));
        }
        obj3DZipBase64 = btoa(bin);
      } else {
        obj3DText = new TextDecoder().decode(u8);
      }
    }
  } catch (e) {
    warnings.push('GET3D_UNAVAILABLE: ' + String(e && e.message ? e.message : e));
  }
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
  obj3DText,
  obj3DZipBase64,
  warnings,
};
"""


def extract_obj_text_from_payload(
    *,
    obj_text: str | None = None,
    obj_zip_b64: str | None = None,
    obj_path: str | Path | None = None,
) -> str:
    """安全提取 Wavefront OBJ 文本，支持纯文本、base64 ZIP（嘉立创EDA V4）与本地 .obj/.zip 文件。"""
    if isinstance(obj_zip_b64, str) and obj_zip_b64.strip():
        raw_bytes = base64.b64decode(obj_zip_b64.strip())
        if len(raw_bytes) > 20 * 1024 * 1024:
            raise LcedaCliError("ARCHIVE_TOO_LARGE", "3D OBJ ZIP base64 大小超过 20MB 上限")
        if raw_bytes.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                obj_entries = [n for n in zf.namelist() if n.lower().endswith(".obj")]
                if obj_entries:
                    obj_entries.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
                    budget = [_MAX_ZIP_TOTAL_BYTES]
                    return _safe_zip_read(zf, obj_entries[0], budget).decode("utf-8", errors="replace")
        return raw_bytes.decode("utf-8", errors="replace")

    if isinstance(obj_text, str) and obj_text.strip():
        return obj_text

    if obj_path is not None:
        p = Path(obj_path)
        if not p.is_file():
            return ""
        if zipfile.is_zipfile(p):
            with zipfile.ZipFile(p, "r") as zf:
                obj_entries = [n for n in zf.namelist() if n.lower().endswith(".obj")]
                if obj_entries:
                    obj_entries.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
                    budget = [_MAX_ZIP_TOTAL_BYTES]
                    return _safe_zip_read(zf, obj_entries[0], budget).decode("utf-8", errors="replace")
            return ""
        return p.read_text(encoding="utf-8", errors="replace")

    return ""


def _parse_obj_groups(obj_text: str) -> dict[str, list[tuple[float, float, float]]]:
    """解析 Wavefront OBJ 文本为 {group_name: [(x, y, z), ...]} 顶点云。"""
    vertices: list[tuple[float, float, float]] = []
    groups: dict[str, list[tuple[float, float, float]]] = {}
    group_seen_idx: dict[str, set[int]] = {}
    cur_group = "__default__"

    for raw_line in obj_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    vx, vy, vz = float(parts[1]), float(parts[2]), float(parts[3])
                    vertices.append((vx, vy, vz))
                    # 若后续无 f 面片，先按当前分组记录顶点索引
                    idx0 = len(vertices) - 1
                    seen = group_seen_idx.setdefault(cur_group, set())
                    if idx0 not in seen:
                        seen.add(idx0)
                        groups.setdefault(cur_group, []).append((vx, vy, vz))
                except ValueError:
                    continue
        elif line.startswith(("o ", "g ")):
            gname = line[2:].strip() or "__default__"
            cur_group = gname
            groups.setdefault(cur_group, [])
            group_seen_idx.setdefault(cur_group, set())
        elif line.startswith("f "):
            parts = line.split()[1:]
            face_pts: list[tuple[float, float, float]] = []
            for tok in parts:
                v_str = tok.split("/")[0]
                if not v_str:
                    continue
                try:
                    vi = int(v_str)
                    v_idx = vi - 1 if vi > 0 else len(vertices) + vi
                    if 0 <= v_idx < len(vertices):
                        face_pts.append(vertices[v_idx])
                except ValueError:
                    continue
            if face_pts:
                # 仅以面片实际引用的顶点为准，清理之前孤立预设
                groups.setdefault(cur_group, []).extend(face_pts)

    return {k: v for k, v in groups.items() if v}


def apply_obj_3d_heights(dut_ir: DutIR, obj_text: str) -> dict[str, Any]:
    """从 Wavefront OBJ 3D 模型提取真实器件高度与 XY 包络并更新 DutIR。"""
    groups = _parse_obj_groups(obj_text)
    if not groups or not dut_ir.components:
        return {
            "matched": 0,
            "total_components": len(dut_ir.components),
            "scale_applied": 1.0,
            "up_axis": "z",
            "updated_designators": [],
        }

    all_pts = [pt for pts in groups.values() for pt in pts]
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    zs = [p[2] for p in all_pts]
    span_x = max(xs) - min(xs)
    span_y = max(ys) - min(ys)
    span_z = max(zs) - min(zs)

    dut_w = max(1.0, dut_ir.outline.width_mm)
    dut_h = max(1.0, dut_ir.outline.height_mm)

    # 自动识别 Y-up vs Z-up
    up_axis = "z"
    if span_y < min(span_x, span_z) * 0.45 and max(span_x, span_z) > 0:
        up_axis = "y"

    def _to_zup(pt: tuple[float, float, float]) -> tuple[float, float, float]:
        if up_axis == "y":
            return (pt[0], -pt[2], pt[1])
        return pt

    has_board_group = any(re.search(r"^(?:board|pcb|substrate|outline)(?:$|[_\-\s])", g, re.I) for g in groups)
    horiz_max = max(span_x, span_z if up_axis == "y" else span_y)
    dut_max = max(dut_w, dut_h)
    ratio = horiz_max / dut_max if dut_max > 0 else 1.0
    if 25.0 <= ratio <= 55.0:
        scale = 0.0254  # mil -> mm
    elif 0.0005 <= ratio <= 0.005 and horiz_max < 1.0:
        scale = 1000.0  # m -> mm
    elif has_board_group and 0.05 <= ratio <= 0.2:
        scale = 10.0  # cm -> mm
    else:
        scale = 1.0

    # 识别 PCB 板体 Z 区间，用于准确计算正/反面净高与穿板伸出量
    board_z0: float | None = None
    board_z1: float | None = None
    board_zs: list[float] = []
    for gname, pts in groups.items():
        if re.search(r"^(?:board|pcb|substrate|outline)(?:$|[_\-\s])", gname, re.I):
            for p in pts:
                board_zs.append(_to_zup(p)[2] * scale)
    if board_zs:
        b0, b1 = min(board_zs), max(board_zs)
        if 0.3 <= (b1 - b0) <= 6.0:
            board_z0, board_z1 = b0, b1

    # 计算每个分组在 Z-up mm 下的包围盒（过滤多器件板中误合为一体的整板网格）
    is_single_ungrouped = len(groups) == 1 and "__default__" in groups
    multi_comp = len(dut_ir.components) > 1
    group_boxes: dict[str, tuple[float, float, float, float, float, float]] = {}
    for gname, pts in groups.items():
        if re.search(r"^(?:board|pcb|substrate|outline)(?:$|[_\-\s])", gname, re.I):
            continue
        if multi_comp and is_single_ungrouped and gname == "__default__":
            continue
        tpts = [_to_zup(p) for p in pts]
        tx = [p[0] * scale for p in tpts]
        ty = [p[1] * scale for p in tpts]
        tz = [p[2] * scale for p in tpts]
        gw_g = max(tx) - min(tx)
        gh_g = max(ty) - min(ty)
        if multi_comp and gw_g >= dut_w * 0.80 and gh_g >= dut_h * 0.80:
            continue
        group_boxes[gname] = (min(tx), min(ty), min(tz), max(tx), max(ty), max(tz))

    matched_groups: set[str] = set()
    updated_designators: list[str] = []

    def _apply_group_to_comp(comp: ComponentRecord, box: tuple[float, float, float, float, float, float]) -> None:
        gx0, gy0, gz0, gx1, gy1, gz1 = box
        if board_z0 is not None and board_z1 is not None:
            if comp.side == "top":
                body_h = gz1 - board_z1
                opp_prot = board_z0 - gz0
            else:
                body_h = board_z0 - gz0
                opp_prot = gz1 - board_z1
            if body_h > 0.15:
                comp.height_mm = round(min(80.0, body_h), 3)
            else:
                comp.height_mm = round(max(0.2, min(80.0, gz1 - gz0)), 3)
            if opp_prot > 0.15:
                comp.through_protrusion_mm = round(min(30.0, opp_prot), 3)
                comp.through_protrusion_source = "model_3d"
        else:
            h_mm = round(max(0.2, min(80.0, gz1 - gz0)), 3)
            comp.height_mm = h_mm
        comp.height_source = "model_3d"
        comp.has_3d_model = True
        gw, gh = gx1 - gx0, gy1 - gy0
        if comp.bbox_mm is not None and gw < dut_max * 1.2 and gh < dut_max * 1.2:
            bx0, by0, bx1, by1 = comp.bbox_mm
            bw = max(0.5, bx1 - bx0)
            bh = max(0.5, by1 - by0)
            # 若 3D 模型坐标与 PCB 坐标同系且尺寸合理，扩展包络（防止误吞整板网格）
            if (
                gw <= max(bw * 4.0, bw + 16.0)
                and gh <= max(bh * 4.0, bh + 16.0)
                and not (gx1 < bx0 - 3.0 or gx0 > bx1 + 3.0 or gy1 < by0 - 3.0 or gy0 > by1 + 3.0)
            ):
                comp.bbox_mm = (
                    round(min(bx0, gx0), 4),
                    round(min(by0, gy0), 4),
                    round(max(bx1, gx1), 4),
                    round(max(by1, gy1), 4),
                )
        if comp.designator:
            updated_designators.append(comp.designator)

    # Pass 1: 按位号精确匹配
    unmatched_comps: list[ComponentRecord] = []
    for comp in dut_ir.components:
        des = comp.designator.strip()
        found_g: str | None = None
        if des:
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(des)}(?![A-Za-z0-9])", re.I)
            for gname in group_boxes:
                if gname in matched_groups:
                    continue
                if pat.search(gname):
                    found_g = gname
                    break
        if found_g is not None:
            matched_groups.add(found_g)
            _apply_group_to_comp(comp, group_boxes[found_g])
        else:
            unmatched_comps.append(comp)

    # Pass 2: 空间 XY 质心最近匹配兜底
    for comp in unmatched_comps:
        best_g: str | None = None
        best_d = 2.5
        for gname, box in group_boxes.items():
            if gname in matched_groups:
                continue
            gx0, gy0, _, gx1, gy1, _ = box
            gw, gh = gx1 - gx0, gy1 - gy0
            if comp.bbox_mm is not None:
                bw = max(0.5, comp.bbox_mm[2] - comp.bbox_mm[0])
                bh = max(0.5, comp.bbox_mm[3] - comp.bbox_mm[1])
                if gw > max(bw * 4.0, bw + 12.0) or gh > max(bh * 4.0, bh + 12.0):
                    continue
            gcx = (gx0 + gx1) * 0.5
            gcy = (gy0 + gy1) * 0.5
            d = math.hypot(gcx - comp.x_mm, gcy - comp.y_mm)
            in_bbox = (
                comp.bbox_mm is not None
                and comp.bbox_mm[0] - 1.0 <= gcx <= comp.bbox_mm[2] + 1.0
                and comp.bbox_mm[1] - 1.0 <= gcy <= comp.bbox_mm[3] + 1.0
            )
            if in_bbox and d < best_d:
                best_d = d
                best_g = gname
        if best_g is not None:
            matched_groups.add(best_g)
            _apply_group_to_comp(comp, group_boxes[best_g])

    if updated_designators:
        updated_set = set(updated_designators)
        dut_ir.warnings = [
            w
            for w in dut_ir.warnings
            if not (w.startswith("ESTIMATED_HEIGHT:") and any(f" {d} " in w or w.endswith(f" {d}") for d in updated_set))
        ]

    return {
        "matched": len(matched_groups),
        "total_components": len(dut_ir.components),
        "scale_applied": scale,
        "up_axis": up_axis,
        "updated_designators": updated_designators,
    }


def extract_from_cli(
    client: LcedaClient,
    session_id: str,
    project_uuid: str | None = None,
    pcb_uuid: str | None = None,
    fetch_3d_heights: bool = True,
) -> DutIR:
    """通过运行中的 lceda-pro CLI 会话抽取真实 PCB 工程为 DutIR。"""
    raw = client.invoke(
        session_id,
        _LIVE_EXTRACT_JS,
        args={"projectUuid": project_uuid, "pcbUuid": pcb_uuid, "fetch3DHeights": fetch_3d_heights},
        timeout_ms=90000,
    )
    if not isinstance(raw, dict):
        raise LcedaCliError("INVALID_EXTRACT_RESULT", f"抽取返回非对象: {type(raw)}")
    dut_ir = _build_dut_ir_from_raw(raw, source_mode="lceda_cli")
    obj_text = extract_obj_text_from_payload(
        obj_text=raw.get("obj3DText") if isinstance(raw.get("obj3DText"), str) else None,
        obj_zip_b64=raw.get("obj3DZipBase64") if isinstance(raw.get("obj3DZipBase64"), str) else None,
    )
    if obj_text.strip():
        apply_obj_3d_heights(dut_ir, obj_text)
    return dut_ir


def _transform_footprint_pad(
    fp_pad: dict[str, Any],
    comp_id: str,
    comp_designator: str,
    comp_layer: int,
    comp_x_mil: float,
    comp_y_mil: float,
    comp_rot_deg: float,
    pad_nets: dict[tuple[str, str], str],
    idx: int,
) -> dict[str, Any]:
    """将封装局部坐标焊盘变换为 PCB 全局坐标焊盘。"""
    px = float(fp_pad.get("x", 0.0))
    py = float(fp_pad.get("y", 0.0))
    local_layer = int(fp_pad.get("layer", 1))
    local_rot = float(fp_pad.get("rotation", 0.0))

    if comp_layer == 2:
        px = -px
        pad_layer = 2 if local_layer == 1 else (1 if local_layer == 2 else 12)
        pad_rot = -local_rot + comp_rot_deg
    else:
        pad_layer = local_layer
        pad_rot = local_rot + comp_rot_deg

    rad = math.radians(comp_rot_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    gx = comp_x_mil + px * ca - py * sa
    gy = comp_y_mil + px * sa + py * ca

    pnum = str(fp_pad.get("padNumber") or "")
    net = pad_nets.get((comp_id, pnum), str(fp_pad.get("net") or ""))
    return {
        "primitiveId": f"{comp_id}_p{pnum}_{idx}",
        "designator": comp_designator,
        "padNumber": pnum,
        "net": net,
        "layer": pad_layer,
        "x": gx,
        "y": gy,
        "rotation": pad_rot,
        "hole": fp_pad.get("hole"),
        "pad": fp_pad.get("pad"),
        "metallization": fp_pad.get("metallization", True),
        "padType": int(fp_pad.get("padType", 0)),
    }


def _parse_epcb_stream(
    text: str,
    footprints: dict[str, list[dict[str, Any]]],
    fp_titles: dict[str, str],
) -> tuple[list[Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """解析 .epcb / .epcb2 行流，支持多 DOCTYPE 隔离、多段 Layer 11 缝合与封装焊盘展开。"""
    outlines: list[Any] = []
    l11_segments: list[list[tuple[float, float]]] = []
    standalone_pads: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    raw_comps: dict[str, dict[str, Any]] = {}
    comp_attrs: dict[str, dict[str, str]] = {}
    pad_nets: dict[tuple[str, str], str] = {}

    cur_doc_type = "PCB"
    for line in text.splitlines():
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
        if rtype == "DOCTYPE" and len(rec) >= 2:
            cur_doc_type = str(rec[1]).upper()
            continue
        if cur_doc_type != "PCB":
            continue

        if rtype == "POLY" and len(rec) >= 6 and rec[4] == 11:
            path_obj = rec[6] if (len(rec) >= 7 and isinstance(rec[5], (int, float))) else rec[5]
            if isinstance(path_obj, list) and path_obj:
                if isinstance(path_obj[0], str) and path_obj[0] in ("R", "CIRCLE"):
                    outlines.append(path_obj)
                else:
                    segs = _parse_poly_segments_mm(path_obj)
                    l11_segments.extend(segs)
                    outlines.append(path_obj)
        elif rtype == "LINE" and len(rec) >= 9 and rec[4] == 11:
            l11_segments.append(
                [
                    (round(float(rec[5]) * MIL_TO_MM, 4), round(float(rec[6]) * MIL_TO_MM, 4)),
                    (round(float(rec[7]) * MIL_TO_MM, 4), round(float(rec[8]) * MIL_TO_MM, 4)),
                ]
            )
        elif rtype == "ARC" and len(rec) >= 10 and rec[4] == 11:
            l11_segments.append(
                _arc_points_mm(
                    float(rec[5]) * MIL_TO_MM,
                    float(rec[6]) * MIL_TO_MM,
                    float(rec[7]) * MIL_TO_MM,
                    float(rec[8]) * MIL_TO_MM,
                    float(rec[9]),
                )
            )
        elif rtype == "PAD" and len(rec) >= 11:
            standalone_pads.append(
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
            # .epcb 格式在 rec[4] 多一个 ruleName 字符串: ["VIA", id, 0, net, ruleName, x, y, holeDia, dia, ...]
            if len(rec) >= 9 and isinstance(rec[4], str):
                vx, vy, vhole, vdia = float(rec[5]), float(rec[6]), float(rec[7]), float(rec[8])
            else:
                vx, vy, vhole, vdia = float(rec[4]), float(rec[5]), float(rec[6]), float(rec[7])
            vias.append(
                {
                    "primitiveId": str(rec[1]),
                    "net": str(rec[3] or ""),
                    "x": vx,
                    "y": vy,
                    "holeDiameter": vhole,
                    "diameter": vdia,
                    "tentedBottom": True,
                }
            )
        elif rtype == "COMPONENT" and len(rec) >= 7:
            cid = str(rec[1])
            meta = rec[7] if (len(rec) > 7 and isinstance(rec[7], dict)) else {}
            raw_comps[cid] = {
                "primitiveId": cid,
                "layer": int(rec[3]),
                "x": float(rec[4]),
                "y": float(rec[5]),
                "rotation": float(rec[6]),
                "designator": str(rec[7]) if (len(rec) > 7 and isinstance(rec[7], str)) else "",
                "footprint": str(rec[8]) if len(rec) > 8 else "",
                "name": str(meta.get("Name") or ""),
                "model3D": bool(meta.get("3D Model")),
            }
        elif rtype == "ATTR" and len(rec) >= 9 and rec[3]:
            cid = str(rec[3])
            comp_attrs.setdefault(cid, {})[str(rec[7])] = str(rec[8] or "")
        elif rtype == "PAD_NET" and len(rec) >= 4:
            pad_nets[(str(rec[1]), str(rec[2]))] = str(rec[3] or "")

    if l11_segments:
        stitched = _stitch_outline_segments_mm(l11_segments)
        if len(stitched) >= 3:
            outlines.insert(0, [{"x": x / MIL_TO_MM, "y": y / MIL_TO_MM} for x, y in stitched])

    components: list[dict[str, Any]] = []
    pads: list[dict[str, Any]] = list(standalone_pads)
    for cid, comp in raw_comps.items():
        attrs = comp_attrs.get(cid, {})
        des = attrs.get("Designator") or comp["designator"]
        fp_ref = attrs.get("Footprint") or comp["footprint"]
        fp_name = fp_titles.get(fp_ref, fp_ref)
        if not fp_name or _is_hex_uuid(fp_name):
            for cand_k in ("Supplier Footprint", "3D Model Title", "Footprint"):
                cand_v = str(attrs.get(cand_k) or "").strip()
                if cand_v and not _is_hex_uuid(cand_v):
                    fp_name = cand_v
                    break
        comp["designator"] = des
        comp["footprint"] = fp_name
        comp["name"] = attrs.get("Name") or comp["name"]
        comp["supplierId"] = str(attrs.get("Supplier Part") or attrs.get("SupplierId") or attrs.get("LCSC") or "")
        comp["model3DTitle"] = str(attrs.get("3D Model Title") or "")
        comp["otherProperty"] = dict(attrs)
        components.append(comp)
        for idx, fp_pad in enumerate(footprints.get(fp_ref, [])):
            pads.append(
                _transform_footprint_pad(
                    fp_pad,
                    cid,
                    des,
                    comp["layer"],
                    comp["x"],
                    comp["y"],
                    comp["rotation"],
                    pad_nets,
                    idx,
                )
            )

    return outlines, pads, vias, components


def _parse_efoo_pads(text: str) -> tuple[str, list[dict[str, Any]]]:
    title = ""
    pads: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, list) or not rec:
            continue
        if rec[0] == "HEAD" and len(rec) >= 2 and isinstance(rec[1], dict):
            title = str(rec[1].get("title") or "")
        elif rec[0] == "PAD" and len(rec) >= 11:
            pads.append(
                {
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
    return title, pads


def _parse_epru_stream(text: str) -> tuple[str, list[Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """解析 EasyEDA Pro v2.2+ .epru 管道分隔 JSON 流。"""
    footprints: dict[str, list[dict[str, Any]]] = {}
    fp_titles: dict[str, str] = {}
    pcb_title = ""
    outlines: list[Any] = []
    l11_segments: list[list[tuple[float, float]]] = []
    standalone_pads: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    raw_comps: dict[str, dict[str, Any]] = {}
    comp_attrs: dict[str, dict[str, str]] = {}
    pad_nets: dict[tuple[str, str], str] = {}

    cur_doc = ""
    cur_fp_uuid = ""

    for line in text.splitlines():
        segs = line.split("|")
        try:
            hdr = json.loads(segs[0])
        except Exception:
            continue
        rtype = str(hdr.get("type") or "")
        if rtype == "DOCHEAD":
            meta: dict[str, Any] = {}
            for s in segs[1:]:
                if s.strip().startswith("{"):
                    try:
                        meta = json.loads(s)
                        break
                    except Exception:
                        pass
            cur_doc = str(meta.get("docType") or "").upper()
            if cur_doc == "FOOTPRINT":
                cur_fp_uuid = str(meta.get("uuid") or "")
                footprints.setdefault(cur_fp_uuid, [])
            elif cur_doc == "PCB":
                for s in segs[1:]:
                    if '"title"' in s:
                        try:
                            tmeta = json.loads(s)
                            if tmeta.get("title"):
                                pcb_title = str(tmeta["title"])
                        except Exception:
                            pass
            continue

        body: dict[str, Any] = {}
        for s in segs[1:]:
            if s.strip().startswith("{"):
                try:
                    body = json.loads(s)
                    break
                except Exception:
                    pass

        if cur_doc == "FOOTPRINT" and cur_fp_uuid:
            if rtype == "PAD" and body:
                hole_obj = body.get("hole")
                hole_arg = None
                if isinstance(hole_obj, dict) and hole_obj.get("holeWidth"):
                    hole_arg = ["ROUND", float(hole_obj["holeWidth"])]
                pad_shape = body.get("padShape") or body.get("pad") or ["ELLIPSE", 30, 30]
                footprints[cur_fp_uuid].append(
                    {
                        "layer": int(body.get("layerId", 1)),
                        "padNumber": str(body.get("num") or ""),
                        "x": float(body.get("centerX", 0.0)),
                        "y": float(body.get("centerY", 0.0)),
                        "rotation": float(body.get("padAngle", 0.0)),
                        "hole": hole_arg,
                        "pad": pad_shape,
                        "metallization": bool(body.get("metallization", True)),
                        "padType": 0,
                    }
                )
        elif cur_doc == "PCB":
            if rtype == "POLY" and int(body.get("layerId", 0)) == 11:
                path_obj = body.get("path")
                if isinstance(path_obj, list) and path_obj:
                    if isinstance(path_obj[0], str) and path_obj[0] in ("R", "CIRCLE"):
                        outlines.append(path_obj)
                    else:
                        l11_segments.extend(_parse_poly_segments_mm(path_obj))
                        outlines.append(path_obj)
            elif rtype == "LINE" and int(body.get("layerId", 0)) == 11:
                l11_segments.append(
                    [
                        (round(float(body.get("startX", 0.0)) * MIL_TO_MM, 4), round(float(body.get("startY", 0.0)) * MIL_TO_MM, 4)),
                        (round(float(body.get("endX", 0.0)) * MIL_TO_MM, 4), round(float(body.get("endY", 0.0)) * MIL_TO_MM, 4)),
                    ]
                )
            elif rtype == "ARC" and int(body.get("layerId", 0)) == 11:
                l11_segments.append(
                    _arc_points_mm(
                        float(body.get("startX", 0.0)) * MIL_TO_MM,
                        float(body.get("startY", 0.0)) * MIL_TO_MM,
                        float(body.get("endX", 0.0)) * MIL_TO_MM,
                        float(body.get("endY", 0.0)) * MIL_TO_MM,
                        float(body.get("angle", 0.0)),
                    )
                )
            elif rtype == "PAD" and body:
                hole_obj = body.get("hole")
                hole_arg = None
                if isinstance(hole_obj, dict) and hole_obj.get("holeWidth"):
                    hole_arg = ["ROUND", float(hole_obj["holeWidth"])]
                standalone_pads.append(
                    {
                        "primitiveId": str(hdr.get("id") or ""),
                        "net": str(body.get("netName") or ""),
                        "layer": int(body.get("layerId", 1)),
                        "padNumber": str(body.get("num") or ""),
                        "x": float(body.get("centerX", 0.0)),
                        "y": float(body.get("centerY", 0.0)),
                        "rotation": float(body.get("padAngle", 0.0)),
                        "hole": hole_arg,
                        "pad": body.get("padShape") or ["ELLIPSE", 30, 30],
                        "metallization": bool(body.get("metallization", True)),
                        "padType": 0,
                    }
                )
            elif rtype == "VIA" and body:
                vias.append(
                    {
                        "primitiveId": str(hdr.get("id") or ""),
                        "net": str(body.get("netName") or ""),
                        "x": float(body.get("centerX", 0.0)),
                        "y": float(body.get("centerY", 0.0)),
                        "holeDiameter": float(body.get("holeDiameter", 12.0)),
                        "diameter": float(body.get("viaDiameter", 24.0)),
                        "tentedBottom": True,
                    }
                )
            elif rtype == "COMPONENT" and body:
                cid = str(hdr.get("id") or "")
                attrs = body.get("attrs") if isinstance(body.get("attrs"), dict) else {}
                raw_comps[cid] = {
                    "primitiveId": cid,
                    "layer": int(body.get("layerId", 1)),
                    "x": float(body.get("x", 0.0)),
                    "y": float(body.get("y", 0.0)),
                    "rotation": float(body.get("angle", 0.0)),
                    "designator": "",
                    "footprint": str(body.get("footprint") or ""),
                    "name": str(attrs.get("Name") or ""),
                    "model3D": bool(attrs.get("3D Model")),
                }
            elif rtype == "ATTR" and body.get("parentId"):
                cid = str(body["parentId"])
                comp_attrs.setdefault(cid, {})[str(body.get("key") or "")] = str(body.get("value") or "")
            elif rtype == "PAD_NET" and hdr.get("id"):
                try:
                    pn_id = json.loads(str(hdr["id"]))
                    if isinstance(pn_id, list) and len(pn_id) >= 3:
                        pad_nets[(str(pn_id[1]), str(pn_id[2]))] = str(body.get("padNet") or "")
                except Exception:
                    pass

    if l11_segments:
        stitched = _stitch_outline_segments_mm(l11_segments)
        if len(stitched) >= 3:
            outlines.insert(0, [{"x": x / MIL_TO_MM, "y": y / MIL_TO_MM} for x, y in stitched])

    components: list[dict[str, Any]] = []
    pads: list[dict[str, Any]] = list(standalone_pads)
    for cid, comp in raw_comps.items():
        attrs = comp_attrs.get(cid, {})
        des = attrs.get("Designator") or comp["designator"]
        fp_ref = attrs.get("Footprint") or comp["footprint"]
        fp_name = fp_titles.get(fp_ref, fp_ref)
        if not fp_name or _is_hex_uuid(fp_name):
            for cand_k in ("Supplier Footprint", "3D Model Title", "Footprint"):
                cand_v = str(attrs.get(cand_k) or "").strip()
                if cand_v and not _is_hex_uuid(cand_v):
                    fp_name = cand_v
                    break
        comp["designator"] = des
        comp["footprint"] = fp_name
        comp["name"] = attrs.get("Name") or comp["name"]
        comp["supplierId"] = str(attrs.get("Supplier Part") or attrs.get("SupplierId") or attrs.get("LCSC") or "")
        comp["model3DTitle"] = str(attrs.get("3D Model Title") or "")
        comp["otherProperty"] = dict(attrs)
        components.append(comp)
        for idx, fp_pad in enumerate(footprints.get(fp_ref, [])):
            pads.append(
                _transform_footprint_pad(
                    fp_pad,
                    cid,
                    des,
                    comp["layer"],
                    comp["x"],
                    comp["y"],
                    comp["rotation"],
                    pad_nets,
                    idx,
                )
            )

    return pcb_title, outlines, pads, vias, components


_MAX_ZIP_ENTRIES = 2_000
_MAX_ZIP_ENTRY_BYTES = 50 * 1024 * 1024
_MAX_ZIP_TOTAL_BYTES = 150 * 1024 * 1024
_ZIP_CHUNK_BYTES = 65536


def _safe_zip_read(zf: zipfile.ZipFile, name: str, remaining_budget: list[int]) -> bytes:
    info = zf.getinfo(name)
    if info.file_size > _MAX_ZIP_ENTRY_BYTES:
        raise LcedaCliError("ARCHIVE_TOO_LARGE", f"压缩包条目 {name} 解压大小超过上限 ({_MAX_ZIP_ENTRY_BYTES} bytes)")
    if info.file_size > remaining_budget[0]:
        raise LcedaCliError("ARCHIVE_TOO_LARGE", f"压缩包总解压大小超过上限 ({_MAX_ZIP_TOTAL_BYTES} bytes)")
    chunks: list[bytes] = []
    read_total = 0
    with zf.open(info, "r") as fh:
        while True:
            chunk = fh.read(_ZIP_CHUNK_BYTES)
            if not chunk:
                break
            read_total += len(chunk)
            if read_total > _MAX_ZIP_ENTRY_BYTES:
                raise LcedaCliError("ARCHIVE_TOO_LARGE", f"压缩包条目 {name} 实际解压大小超过上限 ({_MAX_ZIP_ENTRY_BYTES} bytes)")
            remaining_budget[0] -= len(chunk)
            if remaining_budget[0] < 0:
                raise LcedaCliError("ARCHIVE_TOO_LARGE", f"压缩包总解压大小超过上限 ({_MAX_ZIP_TOTAL_BYTES} bytes)")
            chunks.append(chunk)
    return b"".join(chunks)


def extract_from_eprj3(path: str | Path, eda_cli_path: str | None = None) -> DutIR:
    """离线解析 .eprj3 文件夹、.epro/.epro2 压缩包或 .epcb2 行流文件为 DutIR。"""
    del eda_cli_path
    p = Path(path)
    if not p.exists():
        raise LcedaCliError("PATH_NOT_FOUND", f"输入路径不存在: {path}")

    project_name = p.stem

    # 1. 处理 .epro / .epro2 ZIP 压缩包
    if p.is_file() and zipfile.is_zipfile(p):
        with zipfile.ZipFile(p, "r") as zf:
            names = zf.namelist()
            if len(names) > _MAX_ZIP_ENTRIES:
                raise LcedaCliError("ARCHIVE_TOO_LARGE", f"压缩包条目数超过上限 ({len(names)} > {_MAX_ZIP_ENTRIES})")
            remaining_budget = [_MAX_ZIP_TOTAL_BYTES]
            epru_files = [n for n in names if n.lower().endswith(".epru")]
            if epru_files:
                pcb_title, outlines, pads, vias, components = _parse_epru_stream(
                    _safe_zip_read(zf, epru_files[0], remaining_budget).decode("utf-8", errors="replace")
                )
                return _build_dut_ir_from_raw(
                    {
                        "projectName": pcb_title or project_name,
                        "outlines": outlines,
                        "pads": pads,
                        "vias": vias,
                        "components": components,
                        "warnings": [],
                    },
                    source_mode="eprj3_offline",
                )

            pcb_files = [n for n in names if n.lower().endswith((".epcb", ".epcb2"))]
            if not pcb_files:
                raise LcedaCliError("EPCB2_NOT_FOUND", f"未在 {path} 中找到 .epcb/.epcb2/.epru 设计文件。")

            # 优先选取最大的 .epcb 文件（通常为主板而非空白子板）
            pcb_files.sort(key=lambda n: zf.getinfo(n).file_size, reverse=True)
            footprints: dict[str, list[dict[str, Any]]] = {}
            fp_titles: dict[str, str] = {}
            for fn in names:
                if fn.lower().endswith(".efoo"):
                    stem = Path(fn).stem
                    title, fp_pads = _parse_efoo_pads(_safe_zip_read(zf, fn, remaining_budget).decode("utf-8", errors="replace"))
                    footprints[stem] = fp_pads
                    if title:
                        fp_titles[stem] = title

            outlines, pads, vias, components = _parse_epcb_stream(
                _safe_zip_read(zf, pcb_files[0], remaining_budget).decode("utf-8", errors="replace"),
                footprints,
                fp_titles,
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

    # 2. 处理 .epcb2 / .epcb 单文件或 .eprj3 目录
    epcb_file: Path | None = None
    footprints: dict[str, list[dict[str, Any]]] = {}
    fp_titles: dict[str, str] = {}
    if p.is_file() and p.suffix.lower() in (".epcb2", ".epcb"):
        epcb_file = p
    elif p.is_dir():
        proj_json = p / "project.json"
        if proj_json.is_file():
            try:
                meta = json.loads(proj_json.read_text(encoding="utf-8"))
                project_name = str(meta.get("friendlyName") or meta.get("name") or project_name)
            except Exception:
                pass
        for fn in p.rglob("*.efoo"):
            stem = fn.stem
            title, fp_pads = _parse_efoo_pads(fn.read_text(encoding="utf-8", errors="replace"))
            footprints[stem] = fp_pads
            if title:
                fp_titles[stem] = title
        candidates = list(p.rglob("*.epcb2")) + list(p.rglob("*.epcb"))
        if candidates:
            candidates.sort(key=lambda f: f.stat().st_size, reverse=True)
            epcb_file = candidates[0]

    if epcb_file is None or not epcb_file.is_file():
        raise LcedaCliError("EPCB2_NOT_FOUND", f"未在 {path} 中找到 .epcb/.epcb2 设计文件。")

    epcb_text = epcb_file.read_text(encoding="utf-8", errors="replace")
    if epcb_text.lstrip().startswith("{") and "||" in epcb_text[:500]:
        pcb_title, outlines, pads, vias, components = _parse_epru_stream(epcb_text)
        return _build_dut_ir_from_raw(
            {
                "projectName": pcb_title or project_name,
                "outlines": outlines,
                "pads": pads,
                "vias": vias,
                "components": components,
                "warnings": [],
            },
            source_mode="eprj3_offline",
        )

    outlines, pads, vias, components = _parse_epcb_stream(
        epcb_text,
        footprints,
        fp_titles,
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


def extract_from_snapshot_json(
    snapshot_path: str | Path,
    obj_3d_path: str | Path | None = None,
) -> DutIR:
    """从 EasyEDA Pro 伴侣扩展 (.eext) 导出的 PCB 快照 JSON 解析标准化 DutIR。"""
    p = Path(snapshot_path)
    if not p.is_file():
        raise LcedaCliError("SNAPSHOT_NOT_FOUND", f"未找到快照文件: {p}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise LcedaCliError("INVALID_SNAPSHOT_JSON", f"无法解析快照 JSON {p}: {exc}") from exc
    if not isinstance(raw, dict) or not any(k in raw for k in ("outlines", "pads", "components")):
        raise LcedaCliError("INVALID_SNAPSHOT_SCHEMA", f"快照 JSON 缺少 outlines/pads/components 字段: {p}")

    dut_ir = _build_dut_ir_from_raw(raw, source_mode="eda_extension")
    obj_text = extract_obj_text_from_payload(
        obj_text=raw.get("obj3DText") if isinstance(raw.get("obj3DText"), str) else None,
        obj_zip_b64=raw.get("obj3DZipBase64") if isinstance(raw.get("obj3DZipBase64"), str) else None,
        obj_path=obj_3d_path,
    )
    if obj_text.strip():
        apply_obj_3d_heights(dut_ir, obj_text)
    return dut_ir
