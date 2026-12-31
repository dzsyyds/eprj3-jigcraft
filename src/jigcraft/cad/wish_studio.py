"""离线优先的许愿式机电外壳顾问引擎（Wish Studio）。

提供：
1. 6 大参考样式画廊（按真实 PCB 器件自动推荐排序）；
2. 基于真实 PCB 器件的动态烤问引擎（基础 4 题 + 地狱深挖 3 题）；
3. 增量 Patch 状态机（支持烤问选项 / 快捷胶囊 / 自然语言微调 / 3D 点选器件改语义）；
4. 两句人话 3D 打印托管映射与下单指引（零术语、零 API Key 100% 离线可用）。
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from jigcraft.cad.custom_recipe import CustomShellRecipe, MountFeature, _sanitize_engrave_text
from jigcraft.cad.mold_engine import FormShellParams, extract_pcb_features
from jigcraft.ir.models import DutIR

PrintChannel = Literal["home_fdm", "jlc_resin", "jlc_nylon", "auto"]
HardwareKit = Literal["no_tool_snap", "m3_screw", "m2_insert", "pin"]
VentMode = Literal["off", "louver", "hex"]
LedMode = Literal["window", "tube", "off"]
FormStyleKind = Literal["robot", "handheld", "puck", "custom", "open_frame", "sandwich"]

STYLE_GALLERY: list[dict[str, Any]] = [
    {
        "id": "desk_console",
        "title": "桌面斜立小电视",
        "subtitle": "18° 斜面 + 前嵌 2mm 亚克力面板 + 四角脚垫",
        "tag": "桌面颜值",
        "accent": "#2563eb",
        "preset_hint": "desk_mini_tv",
        "form_style": "custom",
        "recipe": {
            "body_shape": "sloped_console",
            "slope_deg": 18.0,
            "corner_radius_mm": 5.0,
            "mount_feature": "desk_feet",
            "ornament": "none",
            "acrylic_faceplate": True,
        },
        "acrylic_faceplate": True,
        "cable_tie_anchors": False,
        "hardware_kit": "m3_screw",
        "vent_mode": "off",
        "led_mode": "window",
        "wall_thickness_mm": 2.2,
    },
    {
        "id": "geek_sandwich",
        "title": "极客三明治透明框",
        "subtitle": "超薄 3D 中框 + 自动导出亚克力面板 DXF，免支撑半小时打完",
        "tag": "省料极速",
        "accent": "#0891b2",
        "preset_hint": "rotary_macropad",
        "form_style": "sandwich",
        "recipe": {
            "body_shape": "rounded_rect",
            "corner_radius_mm": 4.5,
            "mount_feature": "none",
            "ornament": "none",
            "acrylic_faceplate": True,
        },
        "acrylic_faceplate": True,
        "cable_tie_anchors": False,
        "hardware_kit": "m2_insert",
        "vent_mode": "off",
        "led_mode": "window",
        "wall_thickness_mm": 2.2,
    },
    {
        "id": "rm_armor",
        "title": "赛事 / 工程装甲护框",
        "subtitle": "厚壁防撞 + 2020 铝型材卡耳 + XT/CAN 扎带防拉脱",
        "tag": "装车硬核",
        "accent": "#d97706",
        "preset_hint": "rm_power_hub",
        "form_style": "custom",
        "recipe": {
            "body_shape": "rounded_rect",
            "corner_radius_mm": 2.5,
            "mount_feature": "extrusion_2020",
            "ornament": "none",
            "acrylic_faceplate": False,
            "cable_tie_anchors": True,
        },
        "acrylic_faceplate": False,
        "cable_tie_anchors": True,
        "hardware_kit": "m3_screw",
        "vent_mode": "louver",
        "led_mode": "window",
        "wall_thickness_mm": 2.6,
    },
    {
        "id": "handheld_tool",
        "title": "圆润便携 / 握持小工具",
        "subtitle": "大圆角人体工学握把 + 挂绳孔耳，拿手里不硌手",
        "tag": "随身便携",
        "accent": "#7c3aed",
        "preset_hint": "demo_single",
        "form_style": "custom",
        "recipe": {
            "body_shape": "rounded_rect",
            "corner_radius_mm": 8.0,
            "mount_feature": "lanyard_loop",
            "ornament": "handheld_grips",
            "acrylic_faceplate": False,
        },
        "acrylic_faceplate": False,
        "cable_tie_anchors": False,
        "hardware_kit": "no_tool_snap",
        "vent_mode": "off",
        "led_mode": "window",
        "wall_thickness_mm": 2.2,
    },
    {
        "id": "home_minimal",
        "title": "极简家居磁吸 / 上墙盒",
        "subtitle": "无外露螺丝纯卡扣 + 底面 Ø8mm 强磁沉孔 + 散热百叶",
        "tag": "极简隐形",
        "accent": "#059669",
        "preset_hint": "demo_single",
        "form_style": "custom",
        "recipe": {
            "body_shape": "rounded_rect",
            "corner_radius_mm": 6.0,
            "mount_feature": "magnet_recess",
            "ornament": "none",
            "acrylic_faceplate": False,
        },
        "acrylic_faceplate": False,
        "cable_tie_anchors": False,
        "hardware_kit": "no_tool_snap",
        "vent_mode": "louver",
        "led_mode": "window",
        "wall_thickness_mm": 2.2,
    },
    {
        "id": "cute_desk",
        "title": "桌面潮玩萌趣壳",
        "subtitle": "大圆角机身 + 双猫耳装饰 + 四角小脚垫，适合摆桌面",
        "tag": "可爱摆件",
        "accent": "#db2777",
        "preset_hint": "desk_mini_tv",
        "form_style": "custom",
        "recipe": {
            "body_shape": "rounded_rect",
            "corner_radius_mm": 8.5,
            "mount_feature": "desk_feet",
            "ornament": "cat_ears",
            "acrylic_faceplate": False,
        },
        "acrylic_faceplate": False,
        "cable_tie_anchors": False,
        "hardware_kit": "no_tool_snap",
        "vent_mode": "off",
        "led_mode": "window",
        "wall_thickness_mm": 2.2,
    },
]

_STYLE_BY_ID = {item["id"]: item for item in STYLE_GALLERY}

QUICK_CAPSULES: list[dict[str, Any]] = [
    {"id": "rounder", "label": "更圆润", "patch": {"corner_radius_delta": 2.5}},
    {"id": "sharper", "label": "更硬朗", "patch": {"corner_radius_delta": -2.5}},
    {"id": "thinner", "label": "再薄一点", "patch": {"wall_delta": -0.4}},
    {"id": "stronger", "label": "加厚防摔", "patch": {"wall_delta": 0.6}},
    {"id": "toggle_faceplate", "label": "切换亚克力面板", "patch": {"toggle_acrylic_faceplate": True}},
    {"id": "switch_sandwich", "label": "换三明治中框", "patch": {"form_style": "sandwich", "acrylic_faceplate": True}},
    {"id": "switch_open_frame", "label": "换开放护框", "patch": {"form_style": "open_frame", "acrylic_faceplate": False}},
    {"id": "mount_magnet", "label": "加磁吸底", "patch": {"mount_feature": "magnet_recess"}},
    {"id": "mount_2020", "label": "加2020型材耳", "patch": {"mount_feature": "extrusion_2020"}},
    {"id": "toggle_cable_ties", "label": "切换扎带防脱", "patch": {"toggle_cable_tie_anchors": True}},
    {"id": "toggle_vent", "label": "切换散热缝", "patch": {"toggle_vent": True}},
    {"id": "mount_feet", "label": "加桌面脚垫", "patch": {"mount_feature": "desk_feet"}},
]

_CAPSULE_BY_ID = {c["id"]: c for c in QUICK_CAPSULES}

_PRINT_CHANNEL_MAP: dict[str, str] = {
    "home_fdm": "fdm_04",
    "jlc_resin": "jlc_sla",
    "jlc_nylon": "sls_nylon",
    "auto": "fdm_04",
}

_HARDWARE_TO_FASTENER: dict[str, str] = {
    "no_tool_snap": "snap_fit",
    "m3_screw": "m3_screw",
    "m2_insert": "m2_insert",
    "pin": "pin",
}

_ANGLE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:°|度|deg(?:rees?)?)", re.I)
_TUBE_DIA_RE = re.compile(
    r"(?:碳管|抱箍|carbon\s*tube)\D{0,6}(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:mm|毫米)\s*(?:碳管|抱箍)",
    re.I,
)
_ENGRAVE_QUOTED_RE = re.compile(
    r"(?:刻字|印字|文字|雕字|logo|label|engrave)\s*[:：]?\s*[\"“'‘]([^\"”'’]{1,80})[\"”'’]",
    re.I,
)
_ENGRAVE_PLAIN_RE = re.compile(
    r"(?:刻字|印字|雕字|logo|label|engrave)\s*[:：]?\s*([A-Za-z0-9._\- ]{1,80})",
    re.I,
)


class WishDesignState(BaseModel):
    """许愿设计完整可增量编辑状态。"""

    style_id: str = "desk_console"
    form_style: FormStyleKind = "custom"
    recipe: CustomShellRecipe = Field(default_factory=CustomShellRecipe)
    print_channel: PrintChannel = "auto"
    hardware_kit: HardwareKit = "m3_screw"
    acrylic_faceplate: bool = True
    cable_tie_anchors: bool = False
    header_top_cutouts: bool = True
    vent_mode: VentMode = "off"
    led_mode: LedMode = "window"
    wall_thickness_mm: float = Field(default=2.2, ge=1.6, le=4.5)
    clearance_mm: float = Field(default=0.6, ge=0.2, le=2.5)
    component_actions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    answered_questions: dict[str, str] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


def _analyze_board_traits(dut_ir: DutIR | None) -> dict[str, Any]:
    if dut_ir is None:
        return {
            "has_display": False,
            "has_rotary": False,
            "has_button": False,
            "has_header": False,
            "has_power_conn": False,
            "has_can_conn": False,
            "has_led": False,
            "port_count": 0,
            "top_display": [],
            "top_rotary": [],
            "top_buttons": [],
            "top_headers": [],
            "ports": [],
            "leds": [],
        }
    feat = extract_pcb_features(dut_ir)
    displays = [sf.designator for sf in feat.semantic_features if sf.kind == "display"]
    rotaries = [sf.designator for sf in feat.semantic_features if sf.kind == "rotary"]
    buttons = [sf.designator for sf in feat.semantic_features if sf.kind == "button"]
    headers = [
        c.designator
        for c in dut_ir.components
        if c.side == "top"
        and c.keepout_action == "top_cutout"
        and c.semantic_override != "ignore"
    ]
    power_conns = [p.designator for p in feat.ports if p.connector_kind in ("xt30", "xt60")]
    can_conns = [p.designator for p in feat.ports if p.connector_kind == "gh125"]
    return {
        "has_display": bool(displays),
        "has_rotary": bool(rotaries),
        "has_button": bool(buttons),
        "has_header": bool(headers),
        "has_power_conn": bool(power_conns),
        "has_can_conn": bool(can_conns),
        "has_led": bool(feat.leds),
        "port_count": len(feat.ports),
        "top_display": displays,
        "top_rotary": rotaries,
        "top_buttons": buttons,
        "top_headers": headers,
        "ports": [p.designator for p in feat.ports],
        "leds": [l.designator for l in feat.leds],
    }


def list_style_gallery(dut_ir: DutIR | None = None) -> list[dict[str, Any]]:
    """返回 6 张参考样式卡，并按当前 PCB 器件智能评分推荐排序。"""
    traits = _analyze_board_traits(dut_ir)
    cards: list[dict[str, Any]] = []
    for raw in STYLE_GALLERY:
        score = 50
        reason = "通用百搭，可随时在烤问卡中微调"
        sid = raw["id"]
        if sid == "rm_armor":
            if traits["has_power_conn"] or traits["has_can_conn"]:
                score = 98
                reason = "检测到 XT60/XT30 或 GH1.25/CAN 赛事接口"
            elif traits["has_header"]:
                score = 72
                reason = "检测到立式排母，护框与扎带孔更适合频繁插拔"
        elif sid == "geek_sandwich":
            if traits["has_rotary"]:
                score = 96
                reason = "检测到 EC11/旋钮编码器，三明治 + 亚克力面板最出片"
            elif traits["has_display"] and traits["has_button"]:
                score = 84
                reason = "带屏幕与按键，超薄三明治省料且免支撑"
        elif sid == "desk_console":
            if traits["has_display"] and not traits["has_rotary"]:
                score = 95
                reason = "检测到显示屏，18° 斜面桌面视角 + 亚克力视窗最佳"
            elif traits["has_display"]:
                score = 86
                reason = "带显示屏，适合斜立桌面摆件"
        elif sid == "home_minimal":
            if not traits["has_display"] and not traits["has_power_conn"]:
                score = 78
                reason = "紧凑无屏控制板，磁吸纯卡扣外观最利落"
        elif sid == "handheld_tool":
            if traits["has_button"] and not traits["has_power_conn"]:
                score = 76
                reason = "带按键，适合手持握持与挂绳便携"
        elif sid == "cute_desk":
            if traits["has_led"]:
                score = 70
                reason = "带状态/RGB 指示灯，适合做桌面萌趣摆件"

        card = {k: v for k, v in raw.items()}
        card["match_score"] = score
        card["match_reason"] = reason
        card["recommended"] = False
        cards.append(card)

    cards.sort(key=lambda c: (-int(c["match_score"]), c["id"]))
    if cards:
        cards[0]["recommended"] = True
    return cards


def create_initial_state(
    style_id: str = "desk_console",
    dut_ir: DutIR | None = None,
    prompt: str = "",
) -> WishDesignState:
    """根据样式卡创建初始许愿状态，并可选叠加一句初始需求描述。"""
    key = (style_id or "").strip()
    if key not in _STYLE_BY_ID:
        if dut_ir is not None:
            key = list_style_gallery(dut_ir)[0]["id"]
        else:
            key = "desk_console"
    preset = _STYLE_BY_ID[key]
    recipe = CustomShellRecipe.model_validate(preset["recipe"])
    state = WishDesignState(
        style_id=key,
        form_style=preset["form_style"],
        recipe=recipe,
        print_channel="auto",
        hardware_kit=preset["hardware_kit"],
        acrylic_faceplate=bool(preset["acrylic_faceplate"]),
        cable_tie_anchors=bool(preset["cable_tie_anchors"]),
        header_top_cutouts=True,
        vent_mode=preset["vent_mode"],
        led_mode=preset["led_mode"],
        wall_thickness_mm=float(preset["wall_thickness_mm"]),
        clearance_mm=0.6,
        notes=[f"已选参考样式：{preset['title']}"],
    )
    if (prompt or "").strip():
        state, _ = apply_wish_patch(state, prompt=prompt)
    return state


def extract_detected_components(
    dut_ir: DutIR,
    state: WishDesignState | None = None,
) -> list[dict[str, Any]]:
    """提取当前 PCB 的关键交互与避让器件清单（供烤问卡与 3D 点选菜单展示）。"""
    patched_dut = _apply_component_actions_to_dut(dut_ir, state.component_actions if state else {})
    feat = extract_pcb_features(patched_dut)
    port_des = {p.designator for p in feat.ports}
    sem_map = {sf.designator: sf for sf in feat.semantic_features}
    led_des = {l.designator for l in feat.leds}

    items: list[dict[str, Any]] = []
    for comp in patched_dut.components:
        if comp.side != "top":
            continue
        des = comp.designator or ""
        role = comp.semantic_role
        action = "avoid"
        if comp.semantic_override == "ignore":
            action = "ignore"
        elif des in port_des:
            role = "connector"
            action = "side_slot"
        elif des in sem_map:
            sf = sem_map[des]
            role = sf.kind  # type: ignore[assignment]
            action = sf.kind  # display / rotary / button
        elif comp.keepout_action == "top_cutout":
            action = "top_cutout"
        elif comp.keepout_action == "side_slot":
            action = "side_slot"
        elif des in led_des:
            role = "led"
            action = "avoid"
        elif comp.height_mm < 3.0 and role == "generic":
            continue

        items.append(
            {
                "designator": des,
                "name": comp.name or "",
                "footprint": comp.footprint or "",
                "role": role,
                "height_mm": round(float(comp.height_mm), 2),
                "current_action": action,
                "override_active": bool(state and des.upper() in {k.upper() for k in state.component_actions}),
            }
        )
    items.sort(key=lambda x: (-float(x["height_mm"]), x["designator"]))
    return items[:16]


def build_grill_questions(
    dut_ir: DutIR,
    state: WishDesignState,
    *,
    deep_mode: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """根据真实 PCB 器件与当前状态生成大白话烤问卡（基础 4 题 + 地狱深挖 3 题）。"""
    traits = _analyze_board_traits(dut_ir)
    detected = extract_detected_components(dut_ir, state)

    cur_mount = state.recipe.mount_feature
    q_mount = {
        "id": "q_mount",
        "step": 1,
        "title": "这个板子打算装在哪？怎么固定？",
        "subtitle": "不懂结构没关系，按你真实使用场景点一个就好",
        "current_value": cur_mount,
        "options": [
            {
                "id": "desk_feet",
                "label": "放桌面（加防滑脚垫）",
                "desc": "四角垫高，不磨桌面也不蹭底面焊点",
                "badge": "桌搭",
                "patch": {"mount_feature": "desk_feet"},
            },
            {
                "id": "magnet_recess",
                "label": "磁吸贴铁皮（Ø8×2mm 强磁槽）",
                "desc": "底板自动加厚，挖好 4 颗强磁沉孔",
                "badge": "免打孔",
                "patch": {"mount_feature": "magnet_recess"},
            },
            {
                "id": "wall_ears",
                "label": "挂墙 / 锁木板（两侧挂耳）",
                "desc": "左右伸出螺丝耳，直接上墙固定",
                "badge": "上墙",
                "patch": {"mount_feature": "wall_ears"},
            },
            {
                "id": "extrusion_2020",
                "label": "锁 2020 铝型材（机甲/工作台）",
                "desc": "自动避开插口对边长出防转卡耳",
                "badge": "工程",
                "patch": {"mount_feature": "extrusion_2020"},
            },
            {
                "id": "carbon_tube",
                "label": "抱 Ø16mm 碳管（无人机/RM 车架）",
                "desc": "底壳长出防压裂碳管抱箍鞍座",
                "badge": "赛事",
                "patch": {"mount_feature": "carbon_tube", "carbon_tube_dia_mm": 16.0},
            },
            {
                "id": "none",
                "label": "不用额外固定（光溜溜放置）",
                "desc": "最紧凑占空间最小",
                "badge": "极简",
                "patch": {"mount_feature": "none"},
            },
        ],
    }

    # Q2 动态器件处理策略
    found_parts: list[str] = []
    if traits["top_display"]:
        found_parts.append(f"屏幕 {'/'.join(traits['top_display'][:2])}")
    if traits["top_rotary"]:
        found_parts.append(f"旋钮 {'/'.join(traits['top_rotary'][:2])}")
    if traits["top_buttons"]:
        found_parts.append(f"按键 {'/'.join(traits['top_buttons'][:3])}")
    if traits["top_headers"]:
        found_parts.append(f"排母 {'/'.join(traits['top_headers'][:2])}")
    if traits["ports"]:
        found_parts.append(f"侧插口 {'/'.join(traits['ports'][:3])}")
    comp_summary = "、".join(found_parts) if found_parts else "未检测到特殊高大交互件"

    q_components = {
        "id": "q_components",
        "step": 2,
        "title": "板上的关键器件，希望怎么露出来？",
        "subtitle": f"识别到：{comp_summary}（右侧 3D 中也可直接点击任意器件单独修改）",
        "current_value": "open_frame" if state.form_style == "open_frame" else ("cutout_on" if state.header_top_cutouts else "sealed_headers"),
        "options": [
            {
                "id": "cutout_on",
                "label": "自动开窗（推荐：插线/按压/看屏全顾及）",
                "desc": "排母顶开窗、侧口留包胶槽、屏幕与按键精准对齐",
                "badge": "推荐",
                "patch": {"header_top_cutouts": True, "form_style": state.form_style if state.form_style != "open_frame" else "custom"},
            },
            {
                "id": "open_frame",
                "label": "顶面全敞开（调试板 / 插满杜邦线）",
                "desc": "改成开放护框，保护底面和边框，上面随时摸线",
                "badge": "调测",
                "patch": {"form_style": "open_frame", "acrylic_faceplate": False},
            },
            {
                "id": "sealed_headers",
                "label": "排母包在壳内（成品封装防误触）",
                "desc": "关闭立式排母顶开窗，整机外观更完整",
                "badge": "成品",
                "patch": {"header_top_cutouts": False, "form_style": state.form_style if state.form_style != "open_frame" else "custom"},
            },
        ],
    }

    # Q3 人话打印托管 ①
    q_print_channel = {
        "id": "q_print_channel",
        "step": 3,
        "title": "你打算去哪 3D 打印？（自动托管公差与壁厚）",
        "subtitle": "不用管什么是层高/公差/补偿，选渠道就行",
        "current_value": state.print_channel,
        "options": [
            {
                "id": "auto",
                "label": "我不懂，按最稳妥的自动配",
                "desc": "默认免支撑友好余量 + 标准 2.2mm 壁厚",
                "badge": "省心",
                "patch": {"print_channel": "auto"},
            },
            {
                "id": "home_fdm",
                "label": "自家 / 学校 FDM 打印机（拓竹等）",
                "desc": "自动放宽孔径补偿与间隙，避免打紧装不上",
                "badge": "FDM",
                "patch": {"print_channel": "home_fdm"},
            },
            {
                "id": "jlc_resin",
                "label": "嘉立创 3D 打印（树脂 8201 等）",
                "desc": "高精度紧凑公差，表面光滑细节锐利",
                "badge": "高精度",
                "patch": {"print_channel": "jlc_resin"},
            },
            {
                "id": "jlc_nylon",
                "label": "嘉立创尼龙（耐摔 / 赛事防撞）",
                "desc": "强韧耐高温，自动保证可靠最小壁厚",
                "badge": "耐摔",
                "patch": {"print_channel": "jlc_nylon"},
            },
        ],
    }

    # Q4 人话打印托管 ②
    q_hardware_kit = {
        "id": "q_hardware_kit",
        "step": 4,
        "title": "你手头有什么工具和螺丝？",
        "subtitle": "防止打回来发现没买热熔螺母装不起来",
        "current_value": state.hardware_kit,
        "options": [
            {
                "id": "no_tool_snap",
                "label": "什么工具都没有（纯卡扣一按合体）",
                "desc": "零五金件，打完直接咔哒扣上",
                "badge": "零螺丝",
                "patch": {"hardware_kit": "no_tool_snap"},
            },
            {
                "id": "m3_screw",
                "label": "有普通螺丝刀 + M3 螺丝",
                "desc": "最结实通用，适合经常拆装或上车震动",
                "badge": "通用",
                "patch": {"hardware_kit": "m3_screw"},
            },
            {
                "id": "m2_insert",
                "label": "有电烙铁 + M2 热熔铜螺母",
                "desc": "量产手感，反复拧几十次不滑丝",
                "badge": "专业",
                "patch": {"hardware_kit": "m2_insert"},
            },
        ],
    }

    questions: list[dict[str, Any]] = [q_mount, q_components, q_print_channel, q_hardware_kit]

    if deep_mode:
        cur_finish = "sandwich" if state.form_style == "sandwich" else ("acrylic" if state.acrylic_faceplate else "solid_3d")
        questions.append(
            {
                "id": "q_faceplate_finish",
                "step": 5,
                "title": "【地狱深挖】前面板想要哪种质感？",
                "subtitle": "加 2mm 亚克力面板可同步导出 1:1 DXF/SVG 直接去立创面板免费打样",
                "current_value": cur_finish,
                "options": [
                    {
                        "id": "acrylic",
                        "label": "嵌入式 2mm 亚克力面板（推荐）",
                        "desc": "3D 壳顶挖好沉台槽 + 同步导出立创面板图纸",
                        "badge": "颜值王",
                        "patch": {"acrylic_faceplate": True, "form_style": "custom" if state.form_style == "sandwich" else state.form_style},
                    },
                    {
                        "id": "sandwich",
                        "label": "极客三明治中框（零支撑超省料）",
                        "desc": "中心全透，上下夹亚克力面板，极客风拉满",
                        "badge": "省料",
                        "patch": {"form_style": "sandwich", "acrylic_faceplate": True},
                    },
                    {
                        "id": "solid_3d",
                        "label": "纯 3D 打印一体顶盖",
                        "desc": "只打一份 3MF，不额外定制亚克力面板",
                        "badge": "省事",
                        "patch": {"acrylic_faceplate": False, "form_style": "custom" if state.form_style == "sandwich" else state.form_style},
                    },
                ],
            }
        )
        cur_sc = "both" if (state.cable_tie_anchors and state.vent_mode != "off") else (
            "ties" if state.cable_tie_anchors else ("vent" if state.vent_mode != "off" else "clean")
        )
        questions.append(
            {
                "id": "q_strain_and_cooling",
                "step": 6,
                "title": "【地狱深挖】要加防拉脱扎带孔和散热吗？",
                "subtitle": "功率板/常拔插的线缆建议加扎带孔，防止拽断焊盘",
                "current_value": cur_sc,
                "options": [
                    {
                        "id": "both",
                        "label": "扎带防脱 + 百叶散热全加上",
                        "desc": "赛事/电源板黄金组合，抗震又通风",
                        "badge": "硬核",
                        "patch": {"cable_tie_anchors": True, "vent_mode": "louver"},
                    },
                    {
                        "id": "ties",
                        "label": "只要扎带防拉脱孔",
                        "desc": "每个侧插口旁长出扎带锚桥，保护焊盘",
                        "badge": "防扯线",
                        "patch": {"cable_tie_anchors": True, "vent_mode": "off"},
                    },
                    {
                        "id": "vent",
                        "label": "只要顶部百叶散热缝",
                        "desc": "防止封闭积热，适合 ESP32 / 电源芯片",
                        "badge": "散热",
                        "patch": {"cable_tie_anchors": False, "vent_mode": "louver"},
                    },
                    {
                        "id": "clean",
                        "label": "都不要，外观越简洁越好",
                        "desc": "无额外开孔与凸起，防尘更好",
                        "badge": "简洁",
                        "patch": {"cable_tie_anchors": False, "vent_mode": "off"},
                    },
                ],
            }
        )
        questions.append(
            {
                "id": "q_detail_polish",
                "step": 7,
                "title": "【地狱深挖】外壳轮廓手感偏哪种？",
                "subtitle": "直接影响边角圆润度与防摔壁厚",
                "current_value": "soft" if state.recipe.corner_radius_mm >= 7.0 else ("armor" if state.wall_thickness_mm >= 2.5 else "balanced"),
                "options": [
                    {
                        "id": "balanced",
                        "label": "均衡现代（适中圆角 5mm）",
                        "desc": "大多数开源成品的黄金比例",
                        "badge": "默认",
                        "patch": {"corner_radius_mm": 5.0, "wall_thickness_mm": 2.2},
                    },
                    {
                        "id": "soft",
                        "label": "鹅卵石大圆润（圆角 8.5mm）",
                        "desc": "握持顺滑不硌手，像消费电子产品",
                        "badge": "圆润",
                        "patch": {"corner_radius_mm": 8.5, "wall_thickness_mm": 2.2},
                    },
                    {
                        "id": "armor",
                        "label": "硬朗装甲（小圆角 2.5mm + 厚壁 2.8mm）",
                        "desc": "抗冲击耐造，工业/机甲风格",
                        "badge": "防撞",
                        "patch": {"corner_radius_mm": 2.5, "wall_thickness_mm": 2.8},
                    },
                ],
            }
        )

    return questions, detected


def _apply_patch_dict(state: WishDesignState, patch: dict[str, Any]) -> list[str]:
    changes: list[str] = []
    if not patch:
        return changes

    if "form_style" in patch and patch["form_style"] in {"robot", "handheld", "puck", "custom", "open_frame", "sandwich"}:
        val = patch["form_style"]
        if state.form_style != val:
            state.form_style = val
            changes.append(f"形态切换为 {val}")

    if "body_shape" in patch and patch["body_shape"] in {"rounded_rect", "capsule", "octagon", "circle", "sloped_console"}:
        state.recipe.body_shape = patch["body_shape"]
        state.form_style = "custom"
        changes.append(f"基体形状改为 {patch['body_shape']}")

    if "slope_deg" in patch:
        val = max(0.0, min(35.0, float(patch["slope_deg"])))
        state.recipe.slope_deg = val
        if val > 0.0:
            state.recipe.body_shape = "sloped_console"
            state.form_style = "custom"
        changes.append(f"倾斜角度设为 {val:.0f}°")

    if "corner_radius_mm" in patch:
        val = max(1.0, min(14.0, float(patch["corner_radius_mm"])))
        state.recipe.corner_radius_mm = round(val, 2)
        changes.append(f"圆角设为 {val:.1f}mm")

    if "corner_radius_delta" in patch:
        val = max(1.5, min(12.0, float(state.recipe.corner_radius_mm) + float(patch["corner_radius_delta"])))
        state.recipe.corner_radius_mm = round(val, 2)
        changes.append(f"圆角调整为 {val:.1f}mm")

    if "wall_thickness_mm" in patch:
        val = max(1.6, min(4.0, float(patch["wall_thickness_mm"])))
        state.wall_thickness_mm = round(val, 2)
        changes.append(f"壁厚设为 {val:.1f}mm")

    if "wall_delta" in patch:
        val = max(1.6, min(4.0, float(state.wall_thickness_mm) + float(patch["wall_delta"])))
        state.wall_thickness_mm = round(val, 2)
        changes.append(f"壁厚调整为 {val:.1f}mm")

    if "mount_feature" in patch and patch["mount_feature"] in {
        "none",
        "wall_ears",
        "lanyard_loop",
        "desk_feet",
        "magnet_recess",
        "extrusion_2020",
        "carbon_tube",
    }:
        state.recipe.mount_feature = patch["mount_feature"]
        if state.form_style != "custom":
            state.form_style = "custom"
        changes.append(f"固定方式改为 {patch['mount_feature']}")

    if "carbon_tube_dia_mm" in patch:
        d = max(10.0, min(30.0, float(patch["carbon_tube_dia_mm"])))
        state.recipe.carbon_tube_dia_mm = round(d, 1)
        changes.append(f"碳管直径设为 Ø{d:.0f}mm")

    if "ornament" in patch and patch["ornament"] in {"none", "robot_ears", "cat_ears", "handheld_grips", "ribbed_sides"}:
        state.recipe.ornament = patch["ornament"]
        if state.form_style != "custom":
            state.form_style = "custom"
        changes.append(f"外观装饰改为 {patch['ornament']}")

    if "acrylic_faceplate" in patch:
        val = bool(patch["acrylic_faceplate"])
        state.acrylic_faceplate = val
        state.recipe.acrylic_faceplate = val
        changes.append("开启嵌入式亚克力面板 + DXF/SVG" if val else "关闭亚克力面板，改回纯 3D 顶盖")

    if patch.get("toggle_acrylic_faceplate"):
        val = not state.acrylic_faceplate
        state.acrylic_faceplate = val
        state.recipe.acrylic_faceplate = val
        changes.append("开启嵌入式亚克力面板 + DXF/SVG" if val else "关闭亚克力面板，改回纯 3D 顶盖")

    if "cable_tie_anchors" in patch:
        val = bool(patch["cable_tie_anchors"])
        state.cable_tie_anchors = val
        state.recipe.cable_tie_anchors = val
        changes.append("开启接口扎带防拉脱锚点" if val else "关闭接口扎带防拉脱锚点")

    if patch.get("toggle_cable_tie_anchors"):
        val = not state.cable_tie_anchors
        state.cable_tie_anchors = val
        state.recipe.cable_tie_anchors = val
        changes.append("开启接口扎带防拉脱锚点" if val else "关闭接口扎带防拉脱锚点")

    if "header_top_cutouts" in patch:
        val = bool(patch["header_top_cutouts"])
        state.header_top_cutouts = val
        changes.append("开启立式排母顶开窗" if val else "关闭立式排母顶开窗（包在壳内）")

    if "vent_mode" in patch and patch["vent_mode"] in {"off", "louver", "hex"}:
        state.vent_mode = patch["vent_mode"]
        changes.append(f"散热模式改为 {patch['vent_mode']}")

    if patch.get("toggle_vent"):
        state.vent_mode = "louver" if state.vent_mode == "off" else "off"
        changes.append("开启百叶散热缝" if state.vent_mode != "off" else "关闭散热缝")

    if "led_mode" in patch and patch["led_mode"] in {"window", "tube", "off"}:
        state.led_mode = patch["led_mode"]
        changes.append(f"指示灯处理改为 {patch['led_mode']}")

    if "print_channel" in patch and patch["print_channel"] in {"home_fdm", "jlc_resin", "jlc_nylon", "auto"}:
        state.print_channel = patch["print_channel"]
        changes.append(f"打印渠道设为 {patch['print_channel']}")

    if "hardware_kit" in patch and patch["hardware_kit"] in {"no_tool_snap", "m3_screw", "m2_insert", "pin"}:
        state.hardware_kit = patch["hardware_kit"]
        changes.append(f"紧固方案设为 {patch['hardware_kit']}")

    if "top_engrave_text" in patch:
        txt = _sanitize_engrave_text(str(patch["top_engrave_text"] or ""))
        state.recipe.top_engrave_text = txt
        changes.append(f"顶盖刻字改为 “{txt}”" if txt else "清除顶盖刻字")

    return changes


def _extract_incremental_patch_from_prompt(prompt: str, state: WishDesignState) -> dict[str, Any]:
    """仅提取用户本句话明确提到的字段，绝不覆盖未提及的前序配置。"""
    text = (prompt or "").strip()
    low = text.lower()
    patch: dict[str, Any] = {}
    if not text:
        return patch

    # 形态切换
    if any(k in low for k in ("三明治", "sandwich")):
        patch["form_style"] = "sandwich"
        patch["acrylic_faceplate"] = True
    elif any(k in low for k in ("开放", "护框", "敞开", "open frame", "open_frame")):
        patch["form_style"] = "open_frame"
        patch["acrylic_faceplate"] = False
    elif any(k in low for k in ("斜面", "倾斜", "斜立", "小电视", "控制台", "slope")):
        patch["body_shape"] = "sloped_console"
        m_ang = _ANGLE_RE.search(text)
        patch["slope_deg"] = float(m_ang.group(1)) if m_ang else (state.recipe.slope_deg or 18.0)
    elif any(k in low for k in ("八角", "八边", "octagon")):
        patch["body_shape"] = "octagon"
    elif any(k in low for k in ("胶囊", "跑道", "capsule")):
        patch["body_shape"] = "capsule"
    elif any(k in low for k in ("圆饼", "圆形", "circle")):
        patch["body_shape"] = "circle"

    # 圆润 / 硬朗
    if any(k in low for k in ("更圆", "圆润", "大圆角", "soft", "rounder")):
        patch["corner_radius_delta"] = 2.5
    elif any(k in low for k in ("硬朗", "方正", "直角", "sharper", "sharp")):
        patch["corner_radius_delta"] = -2.5

    # 厚薄
    if any(k in low for k in ("变薄", "薄一点", "再薄", "轻薄", "thinner")):
        patch["wall_delta"] = -0.4
    elif any(k in low for k in ("加厚", "厚一点", "防摔", "结实", "stronger", "thicker")):
        patch["wall_delta"] = 0.6

    # 固定挂载
    if any(k in low for k in ("碳管", "抱箍", "carbon tube")):
        patch["mount_feature"] = "carbon_tube"
        m_t = _TUBE_DIA_RE.search(text)
        if m_t:
            patch["carbon_tube_dia_mm"] = float(m_t.group(1) or m_t.group(2))
    elif any(k in low for k in ("2020", "铝型材", "型材", "extrusion")):
        patch["mount_feature"] = "extrusion_2020"
    elif any(k in low for k in ("磁吸", "磁铁", "magnet")):
        patch["mount_feature"] = "magnet_recess"
    elif any(k in low for k in ("壁挂", "挂墙", "挂耳", "wall")):
        patch["mount_feature"] = "wall_ears"
    elif any(k in low for k in ("挂绳", "吊坠", "lanyard")):
        patch["mount_feature"] = "lanyard_loop"
    elif any(k in low for k in ("脚垫", "支脚", "desk feet")):
        patch["mount_feature"] = "desk_feet"

    # 亚克力面板
    if any(k in low for k in ("不要亚克力", "去掉亚克力", "取消面板", "不用面板")):
        patch["acrylic_faceplate"] = False
    elif any(k in low for k in ("亚克力", "面板", "faceplate", "acrylic")):
        patch["acrylic_faceplate"] = True

    # 扎带防拉脱
    if any(k in low for k in ("不要扎带", "去掉扎带", "取消扎带")):
        patch["cable_tie_anchors"] = False
    elif any(k in low for k in ("扎带", "防拉脱", "防脱", "strain relief")):
        patch["cable_tie_anchors"] = True

    # 散热
    if any(k in low for k in ("不要散热", "去掉散热", "关散热")):
        patch["vent_mode"] = "off"
    elif any(k in low for k in ("蜂窝", "hex")):
        patch["vent_mode"] = "hex"
    elif any(k in low for k in ("散热", "百叶", "通风", "vent")):
        patch["vent_mode"] = "louver"

    # 紧固方式
    if any(k in low for k in ("纯卡扣", "卡扣", "免螺丝", "无螺丝", "snap")):
        patch["hardware_kit"] = "no_tool_snap"
    elif any(k in low for k in ("热熔", "m2")):
        patch["hardware_kit"] = "m2_insert"
    elif any(k in low for k in ("m3", "螺丝")):
        patch["hardware_kit"] = "m3_screw"

    # 装饰
    if any(k in low for k in ("猫耳", "cat")):
        patch["ornament"] = "cat_ears"
    elif any(k in low for k in ("握把", "掌机", "手柄", "grip")):
        patch["ornament"] = "handheld_grips"
    elif any(k in low for k in ("防滑", "条纹", "rib")):
        patch["ornament"] = "ribbed_sides"
    elif any(k in low for k in ("机器人", "天线", "robot")):
        patch["ornament"] = "robot_ears"

    # 刻字
    mq = _ENGRAVE_QUOTED_RE.search(text)
    mp = _ENGRAVE_PLAIN_RE.search(text) if not mq else None
    if mq:
        patch["top_engrave_text"] = _sanitize_engrave_text(mq.group(1))
    elif mp:
        patch["top_engrave_text"] = _sanitize_engrave_text(mp.group(1))

    return patch


def apply_wish_patch(
    state: WishDesignState,
    *,
    patch: dict[str, Any] | None = None,
    prompt: str = "",
    capsule_id: str = "",
    question_id: str = "",
    option_id: str = "",
    component_action: dict[str, Any] | None = None,
) -> tuple[WishDesignState, list[str]]:
    """纯增量更新许愿状态，保留所有未提及字段。"""
    next_state = state.model_copy(deep=True)
    changes: list[str] = []

    if capsule_id:
        cap = _CAPSULE_BY_ID.get(str(capsule_id).strip())
        if cap:
            changes.extend(_apply_patch_dict(next_state, cap["patch"]))

    if patch:
        changes.extend(_apply_patch_dict(next_state, patch))

    if (prompt or "").strip():
        inc_patch = _extract_incremental_patch_from_prompt(prompt, next_state)
        if inc_patch:
            changes.extend(_apply_patch_dict(next_state, inc_patch))
        else:
            changes.append(f"暂未识别到对应积木指令：{prompt.strip()[:24]}")

    if component_action and isinstance(component_action, dict):
        des = str(component_action.get("designator") or "").strip().upper()
        act = str(component_action.get("action") or "").strip().lower()
        if des and act in {"auto", "ignore", "avoid", "top_cutout", "side_slot", "button", "display", "rotary"}:
            entry: dict[str, Any] = {"designator": des, "action": act}
            if component_action.get("height_mm") is not None:
                h = max(0.2, min(80.0, float(component_action["height_mm"])))
                entry["height_mm"] = round(h, 2)
            if act == "auto" and "height_mm" not in entry:
                next_state.component_actions.pop(des, None)
                changes.append(f"{des} 恢复自动识别")
            else:
                next_state.component_actions[des] = entry
                h_txt = f" (高度 {entry['height_mm']}mm)" if "height_mm" in entry else ""
                changes.append(f"器件 {des} 设为 {act}{h_txt}")

    if question_id and option_id:
        next_state.answered_questions[str(question_id)] = str(option_id)

    if changes:
        next_state.notes = (next_state.notes + changes)[-12:]
    return next_state, changes


def _apply_component_actions_to_dut(dut_ir: DutIR, actions: dict[str, dict[str, Any]]) -> DutIR:
    patched = dut_ir.model_copy(deep=True)
    if not actions:
        return patched
    norm = {k.strip().upper(): v for k, v in actions.items()}
    for comp in patched.components:
        key = (comp.designator or "").strip().upper()
        if not key or key not in norm:
            continue
        act_obj = norm[key]
        act = str(act_obj.get("action") or "auto").lower()
        if act_obj.get("height_mm") is not None:
            comp.height_mm = round(float(act_obj["height_mm"]), 3)
            comp.height_source = "user_override"
        if act == "ignore":
            comp.semantic_override = "ignore"
            comp.keepout_action = "avoid"
        elif act in {"display", "button", "rotary"}:
            comp.semantic_override = act  # type: ignore[assignment]
            comp.keepout_action = "avoid"
        elif act == "top_cutout":
            comp.semantic_override = "ignore"
            comp.semantic_role = "generic"  # 防止被 header_top_cutouts=False 误跳过
            comp.keepout_action = "top_cutout"
        elif act == "side_slot":
            comp.keepout_action = "side_slot"
        elif act == "avoid":
            comp.semantic_override = "ignore"
            comp.keepout_action = "avoid"
    return patched


def build_print_guide(state: WishDesignState) -> dict[str, Any]:
    """用大白话输出给小白的 3D 打印下单与装配指引。"""
    ch_map = {
        "home_fdm": (
            "家用 / 学校 FDM 切片指引",
            "把 print_plate.3mf 拖进拓竹/切片软件，选 PLA/PETG、0.2mm 层高、15% 填充即可直接打印（已放宽公差，免调支撑）。",
        ),
        "jlc_resin": (
            "嘉立创 3D 打印（光固化树脂）指引",
            "直接上传 print_plate.3mf 到嘉立创 3D 打印，选 8201 透明或普通树脂，公差已按高精度收紧。",
        ),
        "jlc_nylon": (
            "嘉立创 3D 打印（尼龙防撞）指引",
            "上传 print_plate.3mf 选 PA12 尼龙，抗震耐摔，适合装车或高频赛场环境。",
        ),
        "auto": (
            "傻瓜免操心打印指引",
            "直接把 print_plate.3mf 上传嘉立创 3D 打印（8201 树脂/尼龙）或拖进切片软件，已自动做好免支撑与安全余量。",
        ),
    }
    hw_map = {
        "no_tool_snap": "零螺丝纯卡扣：打印完把 PCB 放进去，上下壳轻轻一按咔哒合体。",
        "m3_screw": "普通 M3 螺丝：从顶盖拧入 4 颗 M3 螺丝即可锁紧，结实且方便随时拆装。",
        "m2_insert": "M2 热熔铜螺母：先用电烙铁把 4 颗 M2 螺母压进底壳孔，再拧 M2 螺丝。",
        "pin": "定位销对位：上下壳自带四角定位销孔，可直接插销或配自攻螺钉。",
    }
    headline, material_tip = ch_map.get(state.print_channel, ch_map["auto"])
    assembly_tip = hw_map.get(state.hardware_kit, hw_map["m3_screw"])
    use_fp = bool(state.acrylic_faceplate or state.form_style == "sandwich")
    faceplate_tip = (
        "同步生成的 faceplate.dxf 可直接上传「立创面板定制」下单 2mm 亚克力（透明窗与开孔已按 0.25mm 公差预留）。"
        if use_fp
        else "当前为纯 3D 打印一体壳，无需额外定制亚克力面板。"
    )
    bullets = [material_tip, assembly_tip]
    if use_fp:
        bullets.append(faceplate_tip)
    if state.cable_tie_anchors:
        bullets.append("接口旁已长出扎带防拉脱孔，插线后绑一根小扎带即可防止扯断焊盘。")
    return {
        "headline": headline,
        "material_tip": material_tip,
        "assembly_tip": assembly_tip,
        "faceplate_tip": faceplate_tip,
        "bullets": bullets,
    }


def compile_wish_to_form_params(
    state: WishDesignState,
    dut_ir: DutIR,
) -> tuple[FormShellParams, DutIR, dict[str, Any]]:
    """把许愿状态编译为 FormShellParams + 应用了语义覆写的 DutIR + 大白话打印指引。"""
    patched_dut = _apply_component_actions_to_dut(dut_ir, state.component_actions)
    recipe = state.recipe.model_copy(deep=True)
    recipe.acrylic_faceplate = bool(state.acrylic_faceplate)
    recipe.cable_tie_anchors = bool(state.cable_tie_anchors)

    print_profile = _PRINT_CHANNEL_MAP.get(state.print_channel, "fdm_04")
    fastener_type = _HARDWARE_TO_FASTENER.get(state.hardware_kit, "m3_screw")

    params = FormShellParams(
        style=state.form_style,
        custom_recipe=recipe,
        wall_thickness_mm=float(state.wall_thickness_mm),
        clearance_mm=float(state.clearance_mm),
        led_windows=(state.led_mode == "window"),
        led_light_tubes=(state.led_mode == "tube"),
        vent_grille=False,
        vent_grille_pro=(state.vent_mode != "off"),
        vent_pattern="hex" if state.vent_mode == "hex" else "louver",
        fastener_type=fastener_type,  # type: ignore[arg-type]
        print_profile=print_profile,  # type: ignore[arg-type]
        header_top_cutouts=bool(state.header_top_cutouts),
        acrylic_faceplate=bool(state.acrylic_faceplate or state.form_style == "sandwich"),
        cable_tie_anchors=bool(state.cable_tie_anchors),
        draft_analysis=False,
        render_preview_png=False,
        render_exploded_png=False,
        optimize_print_orientation=False,
    )
    return params, patched_dut, build_print_guide(state)
