"""常见侧插接口插头包胶（Overmold）避让尺寸表与外壳阶梯凹槽切割器。"""

from __future__ import annotations

import math
import re
from typing import Any

import build123d as bd
from build123d import BuildPart, BuildSketch, Locations, Plane, Rectangle, extrude
from pydantic import BaseModel


class PlugOvermoldSpec(BaseModel):
    """插头外包胶标准包络尺寸与凹槽深度。"""

    kind: str
    width_mm: float
    height_mm: float
    recess_depth_mm: float
    label: str


PLUG_OVERMOLD_SPECS: dict[str, PlugOvermoldSpec] = {
    "usb_c": PlugOvermoldSpec(
        kind="usb_c",
        width_mm=12.6,
        height_mm=7.2,
        recess_depth_mm=2.2,
        label="USB-C 插头包胶",
    ),
    "usb_a": PlugOvermoldSpec(
        kind="usb_a",
        width_mm=16.8,
        height_mm=9.2,
        recess_depth_mm=2.4,
        label="USB-A 插头包胶",
    ),
    "micro_usb": PlugOvermoldSpec(
        kind="micro_usb",
        width_mm=11.4,
        height_mm=6.6,
        recess_depth_mm=2.0,
        label="Micro-USB 插头包胶",
    ),
    "dc5521": PlugOvermoldSpec(
        kind="dc5521",
        width_mm=11.5,
        height_mm=11.5,
        recess_depth_mm=2.6,
        label="DC5521 电源插头",
    ),
    "hdmi": PlugOvermoldSpec(
        kind="hdmi",
        width_mm=20.5,
        height_mm=11.2,
        recess_depth_mm=2.4,
        label="HDMI 插头包胶",
    ),
    "rj45": PlugOvermoldSpec(
        kind="rj45",
        width_mm=16.5,
        height_mm=14.5,
        recess_depth_mm=2.2,
        label="RJ45 水晶头",
    ),
    "audio_35": PlugOvermoldSpec(
        kind="audio_35",
        width_mm=9.0,
        height_mm=9.0,
        recess_depth_mm=2.0,
        label="3.5mm 音频插头",
    ),
    "header_254": PlugOvermoldSpec(
        kind="header_254",
        width_mm=0.0,
        height_mm=0.0,
        recess_depth_mm=1.5,
        label="2.54mm 排针插头",
    ),
    "xt30": PlugOvermoldSpec(
        kind="xt30",
        width_mm=11.4,
        height_mm=6.4,
        recess_depth_mm=2.2,
        label="XT30 电源插头",
    ),
    "xt60": PlugOvermoldSpec(
        kind="xt60",
        width_mm=16.8,
        height_mm=9.2,
        recess_depth_mm=2.5,
        label="XT60 大电流插头",
    ),
    "gh125": PlugOvermoldSpec(
        kind="gh125",
        width_mm=9.5,
        height_mm=5.4,
        recess_depth_mm=1.8,
        label="GH1.25/CAN 锁扣插头",
    ),
}

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("usb_c", re.compile(r"TYPE[-_ ]?C|USB[-_ ]?C", re.I)),
    ("micro_usb", re.compile(r"MICRO[-_ ]?USB|USB[-_ ]?MICRO", re.I)),
    ("usb_a", re.compile(r"USB[-_ ]?A\b|USB[-_ ]?HOST|USBA", re.I)),
    ("dc5521", re.compile(r"DC[-_ ]?005|DC[-_ ]?5521|DC[-_ ]?JACK|BARREL", re.I)),
    ("hdmi", re.compile(r"HDMI", re.I)),
    ("rj45", re.compile(r"RJ45|ETHERNET|HR911105", re.I)),
    ("audio_35", re.compile(r"PJ[-_ ]?320|AUDIO[-_ ]?3\.?5|PHONE[-_ ]?JACK|TRRS", re.I)),
    ("xt60", re.compile(r"XT[-_ ]?60", re.I)),
    ("xt30", re.compile(r"XT[-_ ]?30", re.I)),
    ("gh125", re.compile(r"GH[-_ ]?1\.?25|JST[-_ ]?GH|MX[-_ ]?1\.?25|SH[-_ ]?1\.?0|CAN[-_ ]?BUS", re.I)),
    ("header_254", re.compile(r"HDR|HEADER|PIN[-_ ]?HDR|2\.54|SWD|JTAG", re.I)),
]


def classify_port_connector_kind(footprint: str, name: str, designator: str) -> str | None:
    """从封装、器件名与位号识别常见接口插头包胶类型。"""
    text = f"{footprint} {name} {designator}".strip()
    for kind, pat in _PATTERNS:
        if pat.search(text):
            return kind
    return None


def compute_overmold_dimensions(
    kind: str,
    port_width_mm: float,
    port_height_mm: float,
    extra_clearance_mm: float = 0.4,
) -> dict[str, Any]:
    """计算带公差余量的插头包胶凹槽宽、高、切入深度。"""
    spec = PLUG_OVERMOLD_SPECS.get(kind)
    if spec is None:
        return {
            "kind": kind,
            "width_mm": round(float(port_width_mm), 3),
            "height_mm": round(float(port_height_mm), 3),
            "recess_depth_mm": 0.0,
            "label": kind,
        }
    clr = max(0.0, float(extra_clearance_mm))
    if kind == "header_254":
        w = max(float(port_width_mm) + 2.0, 6.0) + clr
        h = max(float(port_height_mm) + 1.8, 5.0) + clr
    else:
        w = max(spec.width_mm, float(port_width_mm)) + clr
        h = max(spec.height_mm, float(port_height_mm)) + clr
    return {
        "kind": spec.kind,
        "width_mm": round(w, 3),
        "height_mm": round(h, 3),
        "recess_depth_mm": round(spec.recess_depth_mm, 3),
        "label": spec.label,
    }


def _distance_to_outer_face(
    center_xy: tuple[float, float],
    normal: tuple[float, float],
    outer_bbox_xy: tuple[float, float, float, float],
) -> float:
    px, py = center_xy
    nx, ny = normal
    ox0, oy0, ox1, oy1 = outer_bbox_xy
    if abs(nx) >= abs(ny):
        return max(0.0, (ox1 - px) if nx > 0 else (px - ox0))
    return max(0.0, (oy1 - py) if ny > 0 else (py - oy0))


def build_port_overmold_recess_parts(
    feat: Any,
    outer_bbox_xy: tuple[float, float, float, float],
    span_xy: float,
    extra_clearance_mm: float = 0.4,
) -> tuple[list[bd.Part], list[dict[str, Any]]]:
    """为所有已识别插头包胶类型的侧插接口生成阶梯凹槽切割体与元数据。"""
    recess_parts: list[bd.Part] = []
    meta_list: list[dict[str, Any]] = []

    for port in getattr(feat, "ports", []) or []:
        kind = getattr(port, "connector_kind", None)
        if not kind or kind not in PLUG_OVERMOLD_SPECS:
            continue

        dims = compute_overmold_dimensions(
            kind,
            float(port.width_mm),
            float(port.height_mm),
            extra_clearance_mm=extra_clearance_mm,
        )
        recess_depth = float(dims["recess_depth_mm"])
        if recess_depth <= 0.1:
            continue

        ow = float(dims["width_mm"])
        oh = float(dims["height_mm"])
        px, py = float(port.center_xy[0]), float(port.center_xy[1])
        nx, ny = float(port.outward_normal[0]), float(port.outward_normal[1])
        ang = math.degrees(math.atan2(ny, nx))
        z_mid = 0.5 * (float(port.z_bot_mm) + float(port.z_top_mm))
        pz0 = z_mid - oh * 0.5

        dist_to_outer = _distance_to_outer_face((px, py), (nx, ny), outer_bbox_xy)
        recess_start = max(1.0, dist_to_outer - recess_depth)
        cut_len = max(span_xy, recess_depth + 8.0)

        with BuildPart() as cutter:
            with BuildSketch(Plane.XY.offset(pz0)):
                with Locations((0.0, 0.0)):
                    Rectangle(cut_len, ow)
            extrude(amount=max(2.0, oh))

        part = cutter.part.translate(bd.Vector(recess_start + cut_len * 0.5, 0.0, 0.0))
        part = part.rotate(bd.Axis.Z, ang).translate(bd.Vector(px, py, 0.0))
        recess_parts.append(part)

        meta_list.append(
            {
                "designator": port.designator,
                "edge": port.edge,
                "connector_kind": kind,
                "label": dims["label"],
                "overmold_width_mm": ow,
                "overmold_height_mm": oh,
                "recess_depth_mm": recess_depth,
                "recess_start_mm": round(recess_start, 3),
                "dist_to_outer_mm": round(dist_to_outer, 3),
            }
        )

    return recess_parts, meta_list
