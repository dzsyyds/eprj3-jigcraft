"""自由参数化外壳声明式配方（CustomShellRecipe）与自然语言解析器。

支持：
1. 离线确定性中英文规则解析（零 GPU、零外网依赖、100% 结构合规）；
2. 可选 OpenAI 兼容 LLM 增强（仅在同时配置 JIGCRAFT_LLM_API_KEY 与 JIGCRAFT_LLM_BASE_URL 时启用）。
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any, Literal

from pydantic import BaseModel, Field

from jigcraft.net_guard import MAX_JSON_RESPONSE_BYTES, safe_urlopen

BodyShape = Literal["rounded_rect", "capsule", "octagon", "circle", "sloped_console"]
MountFeature = Literal[
    "none",
    "wall_ears",
    "lanyard_loop",
    "desk_feet",
    "magnet_recess",
    "extrusion_2020",
    "carbon_tube",
]
OrnamentKind = Literal["none", "robot_ears", "cat_ears", "handheld_grips", "ribbed_sides"]
FastenerKind = Literal["pin", "m2_insert", "m3_screw", "snap_fit"]


class TopCutoutSpec(BaseModel):
    """自定义顶盖屏幕/观察开窗定义。"""

    shape: Literal["rect", "circle"] = "rect"
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    width_mm: float = Field(default=18.0, ge=2.0, le=120.0)
    height_mm: float = Field(default=12.0, ge=2.0, le=120.0)


class CustomShellRecipe(BaseModel):
    """自由定制真 B-Rep 外壳积木配方。"""

    body_shape: BodyShape = "rounded_rect"
    corner_radius_mm: float = Field(default=5.0, ge=0.5, le=20.0)
    extra_margin_mm: float = Field(default=0.0, ge=0.0, le=15.0)
    slope_deg: float = Field(default=0.0, ge=0.0, le=35.0)
    mount_feature: MountFeature = "none"
    ornament: OrnamentKind = "none"
    top_engrave_text: str = Field(default="", max_length=20)
    top_cutouts: list[TopCutoutSpec] = Field(default_factory=list, max_length=4)
    vent_grille_pro: bool = False
    vent_pattern: Literal["louver", "hex"] = "louver"
    led_light_tubes: bool = False
    engrave_depth_mm: float = Field(default=0.4, ge=0.1, le=1.2)
    logo_svg_polylines: list[list[tuple[float, float]]] | None = None
    battery_door: bool = False
    battery_door_width_mm: float = Field(default=32.0, ge=10.0, le=120.0)
    battery_door_height_mm: float = Field(default=22.0, ge=10.0, le=120.0)
    oring_seal_groove: bool = False
    oring_cs_mm: float = Field(default=1.5, ge=0.8, le=3.0)
    oring_compression_pct: float = Field(default=20.0, ge=10.0, le=35.0)
    carbon_tube_dia_mm: float = Field(default=16.0, ge=10.0, le=30.0)
    acrylic_faceplate: bool = False
    cable_tie_anchors: bool = False


class RecipeParseResult(BaseModel):
    """自然语言解析输出（可直接回填面板表单）。"""

    recipe: CustomShellRecipe
    fastener_type: FastenerKind | None = None
    vent_grille: bool | None = None
    generate_mold: bool | None = None
    source: Literal["rules", "llm"] = "rules"
    matched_notes: list[str] = Field(default_factory=list)


_ANGLE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:°|度|deg(?:rees?)?)", re.I)
_DIM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?")
_RADIUS_RE = re.compile(r"(?:圆角|radius)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?", re.I)
_ENGRAVE_QUOTED_RE = re.compile(r"(?:刻字|印字|文字|雕字|logo|label|engrave)\s*[:：]?\s*[\"“'‘]([^\"”'’]{1,80})[\"”'’]", re.I)
_ENGRAVE_PLAIN_RE = re.compile(r"(?:刻字|印字|雕字|logo|label|engrave)\s*[:：]?\s*([A-Za-z0-9._\- ]{1,80})", re.I)


def _sanitize_engrave_text(raw: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "", raw).strip()
    return cleaned[:20]


def _parse_by_rules(prompt: str) -> RecipeParseResult:
    text = (prompt or "").strip()
    low = text.lower()
    notes: list[str] = []

    body_shape: BodyShape = "rounded_rect"
    slope_deg = 0.0
    corner_radius_mm = 5.0
    extra_margin_mm = 0.0
    mount_feature: MountFeature = "none"
    ornament: OrnamentKind = "none"
    top_engrave_text = ""
    top_cutouts: list[TopCutoutSpec] = []
    carbon_tube_dia_mm: float = 16.0
    acrylic_faceplate: bool = False
    cable_tie_anchors: bool = False
    fastener_type: FastenerKind | None = None
    vent_grille: bool | None = None
    generate_mold: bool | None = None

    # 1. 基体形状
    if any(k in low for k in ("斜面", "倾斜", "斜坡", "控制台", "闹钟", "桌面座", "支架", "console", "slope", "tilted", "wedge")):
        body_shape = "sloped_console"
        m_ang = _ANGLE_RE.search(text)
        slope_deg = max(6.0, min(35.0, float(m_ang.group(1)))) if m_ang else 18.0
        notes.append(f"基体: 斜面桌面台 ({slope_deg:.0f}°)")
    elif any(k in low for k in ("八角", "八边", "octagon")):
        body_shape = "octagon"
        notes.append("基体: 八角工业盒")
    elif any(k in low for k in ("跑道", "胶囊", "椭圆", "capsule", "stadium")):
        body_shape = "capsule"
        notes.append("基体: 跑道胶囊")
    elif any(k in low for k in ("圆饼", "圆形", "圆盘", "circle", "round", "puck")):
        body_shape = "circle"
        notes.append("基体: 圆饼")
    else:
        notes.append("基体: 圆角方盒")

    # 2. 圆角半径
    m_rad = _RADIUS_RE.search(text)
    if m_rad:
        corner_radius_mm = max(0.5, min(20.0, float(m_rad.group(1))))
        notes.append(f"圆角: {corner_radius_mm:.1f}mm")
    elif any(k in low for k in ("大圆角", "圆润", "soft")):
        corner_radius_mm = 9.0
        notes.append("圆角: 9.0mm")
    elif any(k in low for k in ("硬朗", "直角", "方正", "sharp")):
        corner_radius_mm = 2.0
        notes.append("圆角: 2.0mm")

    # 3. 挂载附件
    if any(k in low for k in ("碳管", "抱箍", "carbon tube", "tube clamp")):
        mount_feature = "carbon_tube"
        m_dia = re.search(r"[øØdD]?\s*(\d+(?:\.\d+)?)\s*(?:mm|毫米)?\s*(?:碳管|抱箍)?", text)
        m_tube = re.search(r"(?:碳管|抱箍|carbon\s*tube)\D{0,6}(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:mm|毫米)\s*(?:碳管|抱箍)", text, re.I)
        if m_tube:
            raw_d = float(m_tube.group(1) or m_tube.group(2))
            carbon_tube_dia_mm = max(10.0, min(30.0, raw_d))
        elif m_dia and "度" not in m_dia.group(0):
            cand = float(m_dia.group(1))
            if 10.0 <= cand <= 30.0:
                carbon_tube_dia_mm = cand
        notes.append(f"挂载: 碳管抱箍 Ø{carbon_tube_dia_mm:.0f}mm")
    elif any(k in low for k in ("2020", "铝型材", "型材", "extrusion")):
        mount_feature = "extrusion_2020"
        notes.append("挂载: 2020 铝型材卡耳")
    elif any(k in low for k in ("磁吸", "磁铁", "magnet")):
        mount_feature = "magnet_recess"
        notes.append("挂载: 底面磁铁沉孔 (Ø8×2mm)")
    elif any(k in low for k in ("壁挂", "挂墙", "挂耳", "安装耳", "耳片", "wall")):
        mount_feature = "wall_ears"
        notes.append("挂载: 左右壁挂耳")
    elif any(k in low for k in ("挂绳", "钥匙扣", "吊坠", "lanyard", "keychain")):
        mount_feature = "lanyard_loop"
        notes.append("挂载: 挂绳孔耳")
    elif any(k in low for k in ("脚垫", "支脚", "底脚", "桌面脚", "feet", "stand")):
        mount_feature = "desk_feet"
        notes.append("挂载: 四角脚垫")

    # 3.5 亚克力面板与线束扎带防拉脱
    if any(k in low for k in ("亚克力", "面板", "faceplate", "acrylic")):
        acrylic_faceplate = True
        notes.append("面板: 嵌入式亚克力面板 + DXF/SVG")
    if any(k in low for k in ("扎带", "防拉脱", "防脱", "strain relief", "zip tie", "cable tie")):
        cable_tie_anchors = True
        notes.append("线束: 接口扎带防拉脱锚点")

    # 4. 装饰积木
    if any(k in low for k in ("猫耳", "猫咪", "cat")):
        ornament = "cat_ears"
        notes.append("装饰: 双猫耳")
    elif any(k in low for k in ("机器人", "天线", "耳罩", "robot")):
        ornament = "robot_ears"
        notes.append("装饰: 机器人天线")
    elif any(k in low for k in ("掌机", "握把", "手柄", "游戏机", "handheld", "grip")):
        ornament = "handheld_grips"
        notes.append("装饰: 两侧握把")
    elif any(k in low for k in ("防滑", "条纹", "肋条", "凹筋", "rib")):
        ornament = "ribbed_sides"
        notes.append("装饰: 侧边防滑筋")

    # 5. 顶盖刻字
    mq = _ENGRAVE_QUOTED_RE.search(text)
    if mq:
        top_engrave_text = _sanitize_engrave_text(mq.group(1))
    else:
        mp = _ENGRAVE_PLAIN_RE.search(text)
        if mp:
            top_engrave_text = _sanitize_engrave_text(mp.group(1))
    if top_engrave_text:
        notes.append(f"刻字: {top_engrave_text}")

    # 6. 自定义开窗
    if any(k in low for k in ("屏幕", "开窗", "视窗", "oled", "lcd", "display", "window", "cutout")):
        m_dim = _DIM_RE.search(text)
        if m_dim:
            cw = max(2.0, min(120.0, float(m_dim.group(1))))
            ch = max(2.0, min(120.0, float(m_dim.group(2))))
        else:
            cw, ch = 20.0, 12.0
        shape: Literal["rect", "circle"] = "circle" if any(k in low for k in ("圆窗", "圆孔", "圆形开窗", "circle window")) else "rect"
        top_cutouts.append(TopCutoutSpec(shape=shape, offset_x_mm=0.0, offset_y_mm=0.0, width_mm=cw, height_mm=ch))
        notes.append(f"开窗: {shape} {cw:.0f}×{ch:.0f}mm")

    # 7. 联动工程参数
    if any(k in low for k in ("m2", "热熔", "螺母")):
        fastener_type = "m2_insert"
        notes.append("紧固: M2 热熔螺母")
    elif any(k in low for k in ("m3", "沉头")):
        fastener_type = "m3_screw"
        notes.append("紧固: M3 沉头螺钉")
    elif any(k in low for k in ("卡扣", "snap")):
        fastener_type = "snap_fit"
        notes.append("紧固: 悬臂卡扣")

    if any(k in low for k in ("散热", "百叶", "通风", "vent", "grille")):
        vent_grille = True
        notes.append("特征: 顶部散热栅格")
    if any(k in low for k in ("翻模", "模具", "硅胶", "mold")):
        generate_mold = True
        notes.append("模具: 生成两片式翻模")

    recipe = CustomShellRecipe(
        body_shape=body_shape,
        corner_radius_mm=corner_radius_mm,
        extra_margin_mm=extra_margin_mm,
        slope_deg=slope_deg,
        mount_feature=mount_feature,
        ornament=ornament,
        top_engrave_text=top_engrave_text,
        top_cutouts=top_cutouts,
        carbon_tube_dia_mm=carbon_tube_dia_mm,
        acrylic_faceplate=acrylic_faceplate,
        cable_tie_anchors=cable_tie_anchors,
    )
    return RecipeParseResult(
        recipe=recipe,
        fastener_type=fastener_type,
        vent_grille=vent_grille,
        generate_mold=generate_mold,
        source="rules",
        matched_notes=notes,
    )


def _try_parse_by_llm(prompt: str) -> RecipeParseResult | None:
    api_key = os.environ.get("JIGCRAFT_LLM_API_KEY", "").strip()
    base_url = os.environ.get("JIGCRAFT_LLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("JIGCRAFT_LLM_MODEL", "gpt-4o-mini").strip()
    if not api_key or not base_url:
        return None

    sys_prompt = (
        "Convert a user PCB enclosure description into strict JSON matching: "
        '{"recipe":{"body_shape":"rounded_rect|capsule|octagon|circle|sloped_console",'
        '"corner_radius_mm":5.0,"extra_margin_mm":0.0,"slope_deg":0.0,'
        '"mount_feature":"none|wall_ears|lanyard_loop|desk_feet|magnet_recess|extrusion_2020|carbon_tube",'
        '"carbon_tube_dia_mm":16.0,"acrylic_faceplate":false,"cable_tie_anchors":false,'
        '"ornament":"none|robot_ears|cat_ears|handheld_grips|ribbed_sides",'
        '"top_engrave_text":"","top_cutouts":[{"shape":"rect|circle","offset_x_mm":0,"offset_y_mm":0,"width_mm":20,"height_mm":12}]},'
        '"fastener_type":null,"vent_grille":null,"generate_mold":null,"matched_notes":[]}'
    )
    payload = {
        "model": model,
        "temperature": 0.0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    raw_bytes, _ = safe_urlopen(req, timeout=12.0, max_bytes=MAX_JSON_RESPONSE_BYTES, allow_private=True)
    raw = json.loads(raw_bytes.decode("utf-8"))
    content = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    parsed: dict[str, Any] = json.loads(content)
    recipe = CustomShellRecipe.model_validate(parsed.get("recipe") or {})
    notes = [str(n) for n in (parsed.get("matched_notes") or [])][:8]
    notes.append("来源: LLM 语义解析")
    ft = parsed.get("fastener_type")
    if ft not in {"pin", "m2_insert", "m3_screw", "snap_fit"}:
        ft = None
    return RecipeParseResult(
        recipe=recipe,
        fastener_type=ft,
        vent_grille=parsed.get("vent_grille") if isinstance(parsed.get("vent_grille"), bool) else None,
        generate_mold=parsed.get("generate_mold") if isinstance(parsed.get("generate_mold"), bool) else None,
        source="llm",
        matched_notes=notes,
    )


def parse_prompt_to_recipe(prompt: str) -> RecipeParseResult:
    """将一句中英文自然语言描述解析为受限声明式外壳配方。"""
    if not (prompt or "").strip():
        return RecipeParseResult(
            recipe=CustomShellRecipe(),
            source="rules",
            matched_notes=["未输入描述，已使用默认圆角方盒"],
        )
    if os.environ.get("JIGCRAFT_LLM_API_KEY", "").strip() and os.environ.get("JIGCRAFT_LLM_BASE_URL", "").strip():
        try:
            res = _try_parse_by_llm(prompt)
            if res is not None:
                return res
        except Exception as exc:
            fallback = _parse_by_rules(prompt)
            fallback.matched_notes.append(f"LLM 回退离线规则: {exc}")
            return fallback
    return _parse_by_rules(prompt)
