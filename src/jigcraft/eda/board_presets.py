"""内置开源开发板预设库（ESP32-S3 DevKitC / STM32 BluePill / RP2040 Pico / 演示板）。"""

from __future__ import annotations

from typing import Any

from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
)

BOARD_PRESETS: list[dict[str, Any]] = [
    {
        "id": "demo_single",
        "label": "演示主板 (60×40mm)",
        "size_mm": "60.0 × 40.0",
        "description": "默认演示板：Type-C + QFN-48 + 电容 + LED + 6 个底面测试点",
    },
    {
        "id": "esp32_devkit",
        "label": "ESP32-S3 DevKitC (69×28mm)",
        "size_mm": "69.0 × 28.0",
        "description": "双排 2.54mm 排针 + 左边 Type-C + BOOT/RST 按键 + WS2812 RGB 灯",
    },
    {
        "id": "stm32_bluepill",
        "label": "STM32F103 BluePill (53×22.8mm)",
        "size_mm": "53.0 × 22.8",
        "description": "Micro-USB + 右侧 SWD 排针 + LQFP-48 + 复位按键 + 指示灯",
    },
    {
        "id": "rp2040_pico",
        "label": "RP2040 Pico (51×21mm)",
        "size_mm": "51.0 × 21.0",
        "description": "Micro-USB + BOOTSEL 按键 + RP2040 主控 + 4×M2.1 安装孔",
    },
]


def list_board_presets() -> list[dict[str, Any]]:
    """返回内置开源开发板预设元数据。"""
    return [dict(item) for item in BOARD_PRESETS]


def _make_rect_outline(w: float, h: float, t: float = 1.6) -> BoardOutline:
    return BoardOutline(
        points_mm=[(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)],
        bbox_mm=(0.0, 0.0, w, h),
        width_mm=w,
        height_mm=h,
        thickness_mm=t,
    )


def _left_edge_usb_pads(des: str, cx_sig: float, cy: float) -> list[PadRecord]:
    """生成信号脚偏右（+X）的左边缘 USB 焊盘，使推断插口法线指向 -X（朝板外）。"""
    return [
        PadRecord(
            primitive_id=f"pad_{des.lower()}_dp",
            designator=des,
            pad_number="A6",
            net="USB_DP",
            layer_id=1,
            side="top",
            x_mm=cx_sig,
            y_mm=cy + 0.6,
            width_mm=0.35,
            height_mm=0.8,
        ),
        PadRecord(
            primitive_id=f"pad_{des.lower()}_dn",
            designator=des,
            pad_number="A7",
            net="USB_DN",
            layer_id=1,
            side="top",
            x_mm=cx_sig,
            y_mm=cy - 0.6,
            width_mm=0.35,
            height_mm=0.8,
        ),
    ]


def _build_demo_single() -> DutIR:
    tp_specs = [
        ("TP1", "VCC", 14.0, 12.0),
        ("TP2", "GND", 22.0, 12.0),
        ("TP3", "TX", 30.0, 12.0),
        ("TP4", "RX", 38.0, 12.0),
        ("TP5", "SWDIO", 46.0, 12.0),
        ("TP6", "SWCLK", 50.0, 20.0),
    ]
    pads = [
        PadRecord(
            primitive_id=f"pad_{name.lower()}",
            designator=name,
            pad_number="1",
            net=net,
            layer_id=2,
            side="bottom",
            x_mm=x,
            y_mm=y,
            width_mm=1.6,
            height_mm=1.6,
            shape="ELLIPSE",
            hole_diameter_mm=0.0,
            plated=True,
            pad_type=1,
            is_exposed_bottom=True,
        )
        for name, net, x, y in tp_specs
    ]
    nets = {net: [f"pad_{name.lower()}"] for name, net, _, _ in tp_specs}
    return DutIR(
        project_name="Demo_MainBoard",
        source_mode="synthetic",
        outline=_make_rect_outline(60.0, 40.0, 1.6),
        mounting_holes=[
            MountingHole(id="H1", x_mm=4.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="H2", x_mm=56.0, y_mm=4.0, diameter_mm=3.2),
            MountingHole(id="H3", x_mm=56.0, y_mm=36.0, diameter_mm=3.2),
            MountingHole(id="H4", x_mm=4.0, y_mm=36.0, diameter_mm=3.2),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                name="MCU_ESP32",
                footprint="QFN-48",
                side="top",
                x_mm=30.0,
                y_mm=20.0,
                bbox_mm=(23.0, 13.0, 37.0, 27.0),
                height_mm=3.2,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_cap1",
                designator="C1",
                name="CAP_ELEC_470uF",
                footprint="CAP-AE-8x10",
                side="top",
                x_mm=16.0,
                y_mm=26.0,
                bbox_mm=(12.0, 22.0, 20.0, 30.0),
                height_mm=6.2,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_usb1",
                designator="J1",
                name="USB-C",
                footprint="USB-C-16P",
                side="top",
                x_mm=2.5,
                y_mm=20.0,
                bbox_mm=(0.0, 15.5, 6.5, 24.5),
                height_mm=3.3,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_led1",
                designator="D1",
                name="LED_STATUS",
                footprint="LED-0805",
                side="top",
                x_mm=50.0,
                y_mm=20.0,
                bbox_mm=(48.5, 19.0, 51.5, 21.0),
                height_mm=1.1,
                height_source="model_3d",
            ),
        ],
        pads=pads,
        nets=nets,
    )


def _build_esp32_devkit() -> DutIR:
    pads = _left_edge_usb_pads("J1", cx_sig=6.2, cy=14.0)
    return DutIR(
        project_name="ESP32_S3_DevKitC",
        source_mode="synthetic",
        outline=_make_rect_outline(69.0, 28.0, 1.6),
        mounting_holes=[
            MountingHole(id="H1", x_mm=3.2, y_mm=3.2, diameter_mm=2.5),
            MountingHole(id="H2", x_mm=65.8, y_mm=3.2, diameter_mm=2.5),
            MountingHole(id="H3", x_mm=65.8, y_mm=24.8, diameter_mm=2.5),
            MountingHole(id="H4", x_mm=3.2, y_mm=24.8, diameter_mm=2.5),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_j1",
                designator="J1",
                name="TYPE-C",
                footprint="USB-C_SMD-TYPE-C-31-M-12",
                side="top",
                x_mm=3.5,
                y_mm=14.0,
                bbox_mm=(0.0, 9.5, 7.2, 18.5),
                height_mm=3.26,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                name="ESP32-S3-WROOM-1",
                footprint="MODULE_ESP32-S3-WROOM-1",
                side="top",
                x_mm=52.0,
                y_mm=14.0,
                bbox_mm=(39.2, 5.0, 64.7, 23.0),
                height_mm=3.2,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_sw1",
                designator="BTN1",
                name="BOOT",
                footprint="TACT-3x4-SMD",
                side="top",
                x_mm=13.0,
                y_mm=8.5,
                bbox_mm=(11.0, 6.8, 15.0, 10.2),
                height_mm=2.0,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_sw2",
                designator="BTN2",
                name="RST",
                footprint="TACT-3x4-SMD",
                side="top",
                x_mm=13.0,
                y_mm=19.5,
                bbox_mm=(11.0, 17.8, 15.0, 21.2),
                height_mm=2.0,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_d1",
                designator="D1",
                name="WS2812B",
                footprint="LED_WS2812B-2020",
                side="top",
                x_mm=26.0,
                y_mm=14.0,
                bbox_mm=(24.8, 12.8, 27.2, 15.2),
                height_mm=1.2,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_h1",
                designator="H1",
                name="HDR-2.54-1x22",
                footprint="HDR-TH_22P-P2.54-V-M",
                side="top",
                x_mm=34.5,
                y_mm=2.0,
                bbox_mm=(7.5, 0.7, 61.5, 3.3),
                height_mm=8.5,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_h2",
                designator="H2",
                name="HDR-2.54-1x22",
                footprint="HDR-TH_22P-P2.54-V-M",
                side="top",
                x_mm=34.5,
                y_mm=26.0,
                bbox_mm=(7.5, 24.7, 61.5, 27.3),
                height_mm=8.5,
                height_source="model_3d",
            ),
        ],
        pads=pads,
        nets={"USB_DP": ["pad_j1_dp"], "USB_DN": ["pad_j1_dn"]},
    )


def _build_stm32_bluepill() -> DutIR:
    pads = _left_edge_usb_pads("J1", cx_sig=5.4, cy=11.4)
    # 右侧 SWD 排针焊盘偏向板内（-X），使法线指向 +X（朝板外）
    pads.append(
        PadRecord(
            primitive_id="pad_j2_swdio",
            designator="J2",
            pad_number="1",
            net="SWDIO",
            layer_id=1,
            side="top",
            x_mm=47.5,
            y_mm=11.4,
            width_mm=1.0,
            height_mm=1.0,
        )
    )
    return DutIR(
        project_name="STM32F103_BluePill",
        source_mode="synthetic",
        outline=_make_rect_outline(53.0, 22.8, 1.6),
        mounting_holes=[
            MountingHole(id="H1", x_mm=2.8, y_mm=2.8, diameter_mm=2.2),
            MountingHole(id="H2", x_mm=50.2, y_mm=2.8, diameter_mm=2.2),
            MountingHole(id="H3", x_mm=50.2, y_mm=20.0, diameter_mm=2.2),
            MountingHole(id="H4", x_mm=2.8, y_mm=20.0, diameter_mm=2.2),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_j1",
                designator="J1",
                name="MICRO-USB",
                footprint="USB-Micro_SMD",
                side="top",
                x_mm=2.8,
                y_mm=11.4,
                bbox_mm=(0.0, 7.6, 5.8, 15.2),
                height_mm=2.8,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                name="STM32F103C8T6",
                footprint="LQFP-48_7x7mm",
                side="top",
                x_mm=26.5,
                y_mm=11.4,
                bbox_mm=(22.0, 6.9, 31.0, 15.9),
                height_mm=1.6,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_sw1",
                designator="BTN1",
                name="RESET",
                footprint="TACT-3x4-SMD",
                side="top",
                x_mm=13.5,
                y_mm=11.4,
                bbox_mm=(11.5, 9.7, 15.5, 13.1),
                height_mm=2.0,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_led1",
                designator="D1",
                name="LED_PC13",
                footprint="LED-0603",
                side="top",
                x_mm=38.0,
                y_mm=11.4,
                bbox_mm=(37.0, 10.6, 39.0, 12.2),
                height_mm=0.9,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_j2",
                designator="J2",
                name="SWD_HDR",
                footprint="HDR-TH_4P-P2.54",
                side="top",
                x_mm=50.5,
                y_mm=11.4,
                bbox_mm=(49.0, 6.2, 52.8, 16.6),
                height_mm=3.5,
                height_source="model_3d",
            ),
        ],
        pads=pads,
        nets={"USB_DP": ["pad_j1_dp"], "USB_DN": ["pad_j1_dn"], "SWDIO": ["pad_j2_swdio"]},
    )


def _build_rp2040_pico() -> DutIR:
    pads = _left_edge_usb_pads("J1", cx_sig=5.5, cy=10.5)
    return DutIR(
        project_name="RP2040_Pico",
        source_mode="synthetic",
        outline=_make_rect_outline(51.0, 21.0, 1.6),
        mounting_holes=[
            MountingHole(id="H1", x_mm=2.0, y_mm=4.8, diameter_mm=2.1),
            MountingHole(id="H2", x_mm=49.0, y_mm=4.8, diameter_mm=2.1),
            MountingHole(id="H3", x_mm=49.0, y_mm=16.2, diameter_mm=2.1),
            MountingHole(id="H4", x_mm=2.0, y_mm=16.2, diameter_mm=2.1),
        ],
        components=[
            ComponentRecord(
                primitive_id="c_j1",
                designator="J1",
                name="MICRO-USB",
                footprint="USB-Micro_SMD",
                side="top",
                x_mm=3.0,
                y_mm=10.5,
                bbox_mm=(0.0, 6.7, 6.0, 14.3),
                height_mm=2.8,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_sw1",
                designator="BTN1",
                name="BOOTSEL",
                footprint="TACT-3x4-SMD",
                side="top",
                x_mm=12.5,
                y_mm=10.5,
                bbox_mm=(10.5, 8.8, 14.5, 12.2),
                height_mm=2.0,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_u1",
                designator="U1",
                name="RP2040",
                footprint="QFN-56_7x7mm",
                side="top",
                x_mm=27.0,
                y_mm=10.5,
                bbox_mm=(23.5, 7.0, 30.5, 14.0),
                height_mm=1.0,
                height_source="model_3d",
            ),
            ComponentRecord(
                primitive_id="c_led1",
                designator="D1",
                name="LED_GP25",
                footprint="LED-0603",
                side="top",
                x_mm=19.0,
                y_mm=6.2,
                bbox_mm=(18.0, 5.4, 20.0, 7.0),
                height_mm=0.9,
                height_source="model_3d",
            ),
        ],
        pads=pads,
        nets={"USB_DP": ["pad_j1_dp"], "USB_DN": ["pad_j1_dn"]},
    )


_BUILDERS = {
    "demo_single": _build_demo_single,
    "esp32_devkit": _build_esp32_devkit,
    "stm32_bluepill": _build_stm32_bluepill,
    "rp2040_pico": _build_rp2040_pico,
}


def build_board_preset(preset_id: str) -> DutIR:
    """按 preset_id 构造对应开源开发板 DutIR。"""
    key = str(preset_id or "demo_single").strip().lower()
    builder = _BUILDERS.get(key)
    if builder is None:
        valid = ", ".join(_BUILDERS.keys())
        raise ValueError(f"unknown board preset '{preset_id}', expected one of: {valid}")
    return builder()
