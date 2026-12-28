"""ai-codegen 参数化高层几何积木库与 6 套免 API Key 预设模板。

安全约束（SA-01）：
本模块仅暴露纯 build123d 几何构造与度量函数，不包含任何文件/网络/OS I/O。
在 sandbox_worker.py 中通过 _SafeModuleProxy 白名单代理暴露。
"""

from __future__ import annotations

import math
from typing import Any

import build123d as bd
from build123d import Align, BuildPart, BuildSketch, Locations, Mode, Plane, Rotation

ALLOWED_PRIMITIVES_SYMBOLS: frozenset[str] = frozenset(
    {
        "rounded_shell_body",
        "lofted_ergonomic_body",
        "sloped_console_body",
        "ribbed_side_grip",
        "chamfered_bezel",
        "mounting_ear_flange",
        "measure_bbox",
        "check_wall_clearance",
    }
)


def rounded_shell_body(
    w: float,
    h: float,
    z_bot: float,
    z_top: float,
    radius: float = 4.0,
    draft_deg: float = 0.0,
    cx: float = 0.0,
    cy: float = 0.0,
) -> bd.Part:
    """稳健圆角盒体外廓（自动钳制圆角半径防止 OCCT fillet 崩溃）。"""
    ww = max(6.0, float(w))
    hh = max(6.0, float(h))
    dz = max(3.0, float(z_top) - float(z_bot))
    rr = max(0.5, min(float(radius), min(ww, hh) * 0.42))
    with BuildPart() as bp:
        with BuildSketch(Plane.XY.offset(float(z_bot))):
            with Locations((float(cx), float(cy))):
                bd.RectangleRounded(ww, hh, rr)
        bd.extrude(amount=dz, taper=max(-8.0, min(8.0, float(draft_deg))))
    return bp.part


def lofted_ergonomic_body(
    w: float,
    h: float,
    z_bot: float,
    z_top: float,
    waist_scale: float = 0.94,
    top_scale: float = 0.90,
    radius: float = 5.0,
    cx: float = 0.0,
    cy: float = 0.0,
) -> bd.Part:
    """三截面放样人体工学机身（底面 -> 腰部收窄 -> 顶面微收）。"""
    ww = max(8.0, float(w))
    hh = max(8.0, float(h))
    z0, z1 = float(z_bot), float(z_top)
    zm = z0 + (z1 - z0) * 0.55
    ws = max(0.78, min(1.08, float(waist_scale)))
    ts = max(0.72, min(1.05, float(top_scale)))
    r0 = max(0.8, min(float(radius), min(ww, hh) * 0.42))
    rm = max(0.8, min(float(radius) * ws, min(ww * ws, hh * ws) * 0.42))
    rt = max(0.8, min(float(radius) * ts, min(ww * ts, hh * ts) * 0.42))
    try:
        with BuildPart() as bp:
            with BuildSketch(Plane.XY.offset(z0)):
                with Locations((float(cx), float(cy))):
                    bd.RectangleRounded(ww, hh, r0)
            with BuildSketch(Plane.XY.offset(zm)):
                with Locations((float(cx), float(cy))):
                    bd.RectangleRounded(ww * ws, hh * ws, rm)
            with BuildSketch(Plane.XY.offset(z1)):
                with Locations((float(cx), float(cy))):
                    bd.RectangleRounded(ww * ts, hh * ts, rt)
            bd.loft()
        return bp.part
    except Exception:
        return rounded_shell_body(ww, hh, z0, z1, radius=r0, cx=cx, cy=cy)


def sloped_console_body(
    w: float,
    h: float,
    z_bot: float,
    z_top: float,
    slope_deg: float = 12.0,
    radius: float = 4.0,
    cx: float = 0.0,
    cy: float = 0.0,
) -> bd.Part:
    """斜面桌面仪表机身（后高前低，斜切刀体独立 BuildPart 避免坐标系污染）。"""
    base = rounded_shell_body(w, h, z_bot, z_top + max(6.0, math.tan(math.radians(min(30.0, max(2.0, slope_deg)))) * h * 0.5), radius=radius, cx=cx, cy=cy)
    deg = max(2.0, min(28.0, float(slope_deg)))
    try:
        with BuildPart() as cutter:
            with Locations((float(cx), float(cy), float(z_top) + 1.5)):
                with Locations(Rotation(-deg, 0, 0)):
                    bd.Box(
                        float(w) * 2.2,
                        float(h) * 2.4,
                        max(20.0, (float(z_top) - float(z_bot)) * 2.0),
                        align=(Align.CENTER, Align.CENTER, Align.MIN),
                        mode=Mode.ADD,
                    )
        return base - cutter.part
    except Exception:
        return rounded_shell_body(w, h, z_bot, z_top, radius=radius, cx=cx, cy=cy)


def ribbed_side_grip(
    body: bd.Part,
    w: float,
    h: float,
    z_bot: float,
    z_top: float,
    rib_count: int = 5,
    rib_depth: float = 0.9,
    cx: float = 0.0,
    cy: float = 0.0,
) -> bd.Part:
    """在左右侧壁添加防滑凸筋阵列（机甲/工业手持风）。"""
    cnt = max(2, min(10, int(rib_count)))
    depth = max(0.4, min(2.0, float(rib_depth)))
    rib_h = max(2.0, (float(z_top) - float(z_bot)) * 0.65)
    z0 = float(z_bot) + (float(z_top) - float(z_bot) - rib_h) * 0.5
    span_y = max(4.0, float(h) * 0.56)
    step = span_y / max(1, cnt - 1) if cnt > 1 else 0.0
    cur = body
    for side in (-1.0, 1.0):
        # 将防滑筋向内重叠 1.6mm 嵌入机身，确保放样收腰后仍为单一连通实体
        rx = float(cx) + side * (float(w) * 0.5 - 0.5)
        for i in range(cnt):
            ry = float(cy) - span_y * 0.5 + i * step
            try:
                with BuildPart() as rib:
                    with Locations((rx, ry, z0)):
                        bd.Box(depth + 2.4, 1.6, rib_h, align=(Align.CENTER, Align.CENTER, Align.MIN))
                cur = cur + rib.part
            except Exception:
                continue
    return cur


def chamfered_bezel(
    cx: float,
    cy: float,
    w: float,
    h: float,
    z_top: float,
    depth: float = 1.0,
    chamfer_mm: float = 0.5,
) -> bd.Part:
    """顶盖装饰/屏幕倒角边框实体（用于叠加或布尔装饰）。"""
    ww = max(6.0, float(w))
    hh = max(6.0, float(h))
    d = max(0.4, min(3.0, float(depth)))
    with BuildPart() as bp:
        with BuildSketch(Plane.XY.offset(float(z_top) - 0.15)):
            with Locations((float(cx), float(cy))):
                bd.RectangleRounded(ww, hh, max(0.6, min(chamfer_mm * 2.0, min(ww, hh) * 0.25)))
        bd.extrude(amount=d + 0.15, taper=12.0)
    return bp.part


def mounting_ear_flange(
    w: float,
    h: float,
    z_bot: float,
    ear_w: float = 10.0,
    ear_h: float = 12.0,
    hole_dia: float = 3.4,
    thick: float = 3.0,
    cx: float = 0.0,
    cy: float = 0.0,
) -> bd.Part:
    """两侧挂墙安装耳片（含通孔，用于墙面传感器/导轨固定）。"""
    t = max(2.0, float(thick))
    r_hole = max(1.0, float(hole_dia) * 0.5)
    ew = max(6.0, float(ear_w))
    eh = max(8.0, float(ear_h))
    parts: list[bd.Part] = []
    for side in (-1.0, 1.0):
        ex = float(cx) + side * (float(w) * 0.5 + ew * 0.42)
        with BuildPart() as ear:
            with BuildSketch(Plane.XY.offset(float(z_bot))):
                with Locations((ex, float(cy))):
                    bd.RectangleRounded(ew, eh, min(ew, eh) * 0.35)
                with Locations((ex + side * (ew * 0.12), float(cy))):
                    bd.Circle(r_hole, mode=Mode.SUBTRACT)
            bd.extrude(amount=t)
        parts.append(ear.part)
    return parts[0] + parts[1]


def measure_bbox(part: bd.Part) -> dict[str, Any]:
    """返回实体包围盒尺寸与中心（mm）。"""
    bb = part.bounding_box()
    return {
        "min": [round(float(bb.min.X), 3), round(float(bb.min.Y), 3), round(float(bb.min.Z), 3)],
        "max": [round(float(bb.max.X), 3), round(float(bb.max.Y), 3), round(float(bb.max.Z), 3)],
        "size": [round(float(bb.size.X), 3), round(float(bb.size.Y), 3), round(float(bb.size.Z), 3)],
    }


def check_wall_clearance(part: bd.Part, dut: dict[str, Any]) -> dict[str, Any]:
    """快速校核外廓对 PCB 包络的 XY/Z 净距（mm）。"""
    bb = part.bounding_box()
    bx0, by0, bx1, by1 = [float(v) for v in dut["bbox_mm"]]
    return {
        "margin_x_min": round(bx0 - float(bb.min.X), 3),
        "margin_x_max": round(float(bb.max.X) - bx1, 3),
        "margin_y_min": round(by0 - float(bb.min.Y), 3),
        "margin_y_max": round(float(bb.max.Y) - by1, 3),
        "margin_z_top": round(float(bb.max.Z) - (float(dut["thickness_mm"]) + float(dut["max_top_h_mm"])), 3),
        "margin_z_bot": round(-float(dut["max_bot_h_mm"]) - float(bb.min.Z), 3),
    }


KEYLESS_CODEGEN_PRESETS: dict[str, dict[str, str]] = {
    "handheld_console": {
        "label": "掌机人体工学壳 (Handheld)",
        "description": "圆润三截面放样握持机身 + 两侧防滑凸筋 + 顶面装饰框",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 2.2)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 1.8)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"]
body = pr.lofted_ergonomic_body(w, h, z_bot, z_top, waist_scale=0.98, top_scale=0.96, radius=6.0, cx=cx, cy=cy)
body = pr.ribbed_side_grip(body, w, h, z_bot, z_top, rib_count=5, rib_depth=0.9, cx=cx, cy=cy)
outer_solid = body
""",
    },
    "sloped_bench_meter": {
        "label": "斜面桌面仪表 (Sloped Console)",
        "description": "后高前低 12° 俯仰仪表壳 + 顶面微凸边框",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 2.0)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 2.0)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"] + 1.2
outer_solid = pr.sloped_console_body(w, h, z_bot, z_top, slope_deg=10.0, radius=4.5, cx=cx, cy=cy)
""",
    },
    "pebble_wearable": {
        "label": "圆润鹅卵石 (Pebble)",
        "description": "大圆角柔化轮廓 + 轻微拔模，适合桌面小物与穿戴",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 2.8)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 2.8)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"] + 0.8
rad = min(w, h) * 0.28
outer_solid = pr.rounded_shell_body(w, h, z_bot, z_top, radius=rad, draft_deg=2.0, cx=cx, cy=cy)
""",
    },
    "din_industrial_box": {
        "label": "工业导轨方盒 (Industrial Box)",
        "description": "硬朗小圆角工业防护盒 + 顶部强化倒角框",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 2.2)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 2.2)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"]
base = pr.rounded_shell_body(w, h, z_bot, z_top, radius=2.5, draft_deg=0.0, cx=cx, cy=cy)
bezel = pr.chamfered_bezel(cx, cy, w * 0.86, h * 0.82, z_top, depth=0.8, chamfer_mm=0.6)
outer_solid = base + bezel
""",
    },
    "wall_sensor_pod": {
        "label": "挂耳传感器盒 (Wall Sensor)",
        "description": "圆润主体 + 左右两侧 M3 挂墙安装耳片",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 1.8)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 1.8)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"]
base = pr.rounded_shell_body(w, h, z_bot, z_top, radius=5.0, cx=cx, cy=cy)
ears = pr.mounting_ear_flange(w, h, z_bot, ear_w=9.5, ear_h=12.0, hole_dia=3.4, thick=3.0, cx=cx, cy=cy)
outer_solid = base + ears
""",
    },
    "mecha_ribbed_case": {
        "label": "机甲防滑风 (Mecha Ribbed)",
        "description": "硬朗倒角主壳 + 高密防滑侧筋 + 顶部装甲凸台",
        "code": """import primitives as pr
w = dut["width_mm"] + 2.0 * (dut["wall_mm"] + 2.0)
h = dut["height_mm"] + 2.0 * (dut["wall_mm"] + 2.0)
cx, cy = dut["cx"], dut["cy"]
z_bot, z_top = dut["recommended_z_bot"], dut["recommended_z_top"]
base = pr.rounded_shell_body(w, h, z_bot, z_top, radius=2.8, draft_deg=1.5, cx=cx, cy=cy)
base = pr.ribbed_side_grip(base, w, h, z_bot, z_top, rib_count=7, rib_depth=1.1, cx=cx, cy=cy)
outer_solid = base + pr.chamfered_bezel(cx, cy, w * 0.72, h * 0.72, z_top, depth=1.0, chamfer_mm=0.8)
""",
    },
}


def match_preset_for_prompt(prompt: str) -> str | None:
    low = (prompt or "").lower()
    if any(k in low for k in ("掌机", "手持", "手柄", "handheld", "grip")):
        return "handheld_console"
    if any(k in low for k in ("斜面", "仪表", "控制台", "console", "slope", "desk")):
        return "sloped_bench_meter"
    if any(k in low for k in ("鹅卵石", "圆润", "穿戴", "pebble", "wearable")):
        return "pebble_wearable"
    if any(k in low for k in ("工业", "导轨", "方盒", "industrial", "din")):
        return "din_industrial_box"
    if any(k in low for k in ("挂耳", "挂墙", "传感器", "wall", "sensor", "ear")):
        return "wall_sensor_pod"
    if any(k in low for k in ("机甲", "装甲", "防滑", "mecha", "rib")):
        return "mecha_ribbed_case"
    return None
