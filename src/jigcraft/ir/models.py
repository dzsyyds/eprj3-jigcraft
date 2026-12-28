"""标准化中间表示 (IR) 模型。

所有物理尺寸统一规范化为毫米 (mm)，并在元数据中保留来源信息。
"""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class BoardOutline(BaseModel):
    """PCB 板框轮廓（闭合逆时针外环 + 可选内镂空孔洞）。"""

    points_mm: list[tuple[float, float]] = Field(..., min_length=3)
    cutouts_mm: list[list[tuple[float, float]]] = Field(default_factory=list)
    bbox_mm: tuple[float, float, float, float]
    width_mm: float
    height_mm: float
    thickness_mm: float = 1.6
    raw_source: list[Any] | None = None


class MountingHole(BaseModel):
    """机械安装孔 / 定位孔。"""

    id: str
    x_mm: float
    y_mm: float
    diameter_mm: float
    plated: bool = False
    source: Literal["pad", "hole", "cutout"] = "pad"


class PadRecord(BaseModel):
    """PCB 焊盘记录（含器件引脚焊盘与独立焊盘）。"""

    primitive_id: str
    designator: str = ""
    pad_number: str = ""
    net: str = ""
    layer_id: int
    side: Literal["top", "bottom", "through"]
    x_mm: float
    y_mm: float
    rotation_deg: float = 0.0
    width_mm: float
    height_mm: float
    shape: str = "ELLIPSE"
    hole_diameter_mm: float = 0.0
    plated: bool = True
    pad_type: int = 0  # 0=NORMAL, 1=TEST, 2=MARK_POINT
    is_exposed_bottom: bool = False


class ViaRecord(BaseModel):
    """PCB 过孔记录。"""

    primitive_id: str
    net: str = ""
    x_mm: float
    y_mm: float
    diameter_mm: float
    hole_diameter_mm: float
    tented_bottom: bool = True


class ComponentOverride(BaseModel):
    """用户手动覆写的器件高度与避让策略。"""

    designator: str = Field(..., min_length=1, max_length=64)
    height_mm: float | None = Field(default=None, ge=0.1, le=120.0)
    keepout_action: Literal["avoid", "top_cutout", "side_slot", "no_snap"] = "avoid"


class ComponentRecord(BaseModel):
    """PCB 器件记录及其 3D 高度包络。"""

    primitive_id: str
    designator: str = ""
    name: str = ""
    footprint: str = ""
    side: Literal["top", "bottom"] = "top"
    x_mm: float
    y_mm: float
    rotation_deg: float = 0.0
    bbox_mm: tuple[float, float, float, float] | None = None
    height_mm: float
    height_source: Literal["model_3d", "user_override", "package_table", "default_fallback"] = "default_fallback"
    semantic_role: Literal["generic", "header", "shield", "fpc", "led", "power", "connector"] = "generic"
    keepout_action: Literal["avoid", "top_cutout", "side_slot", "no_snap"] = "avoid"
    has_3d_model: bool = False
    supplier_id: str = ""


class DutIR(BaseModel):
    """被测板 (DUT) 标准化中间表示。"""

    schema_version: str = "1.0.0"
    project_name: str
    project_uuid: str | None = None
    pcb_uuid: str | None = None
    source_mode: Literal["lceda_cli", "eprj3_offline", "eda_extension", "synthetic"]
    lceda_version: str | None = None
    units: Literal["mm"] = "mm"
    outline: BoardOutline
    mounting_holes: list[MountingHole] = Field(default_factory=list)
    pads: list[PadRecord] = Field(default_factory=list)
    vias: list[ViaRecord] = Field(default_factory=list)
    components: list[ComponentRecord] = Field(default_factory=list)
    nets: dict[str, list[str]] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class ProbeSpec(BaseModel):
    """弹簧探针 (Pogo-Pin) 物理规格。"""

    name: str
    min_pitch_mm: float
    drill_mm: float
    pad_dia_mm: float
    body_dia_mm: float


PROBE_SPECS: dict[str, ProbeSpec] = {
    "P100": ProbeSpec(
        name="P100",
        min_pitch_mm=2.54,
        drill_mm=1.70,
        pad_dia_mm=2.40,
        body_dia_mm=1.36,
    ),
    "P75": ProbeSpec(
        name="P75",
        min_pitch_mm=1.90,
        drill_mm=1.30,
        pad_dia_mm=1.90,
        body_dia_mm=1.02,
    ),
    "P50": ProbeSpec(
        name="P50",
        min_pitch_mm=1.27,
        drill_mm=0.90,
        pad_dia_mm=1.40,
        body_dia_mm=0.68,
    ),
}


class ProbeAssignment(BaseModel):
    """单根探针的确定性分配结果（含 DUT 与镜像底板坐标）。"""

    probe_index: int
    net: str
    probe_type: str
    source_primitive_id: str
    source_kind: Literal["pad", "via"] = "pad"
    designator: str = ""
    pad_number: str = ""
    dut_x_mm: float
    dut_y_mm: float
    # X 轴镜像翻转：DUT 底面朝下扣入治具底板顶面时，carrier_x = 2 * mirror_axis_x - dut_x, carrier_y = dut_y
    carrier_x_mm: float
    carrier_y_mm: float
    score: float
    notes: list[str] = Field(default_factory=list)


class ProbeIssue(BaseModel):
    """探针规划过程中产生的错误或降级告警。"""

    net: str
    code: Literal[
        "NO_EXPOSED_BOTTOM_PAD",
        "PITCH_CONFLICT",
        "NET_NOT_FOUND",
        "DOWNGRADED_PROBE_TYPE",
    ]
    severity: Literal["error", "warning"]
    message: str
    conflicting_net: str | None = None
    min_distance_mm: float | None = None
    suggested_action: str = ""
    suggested_testpoint_mm: tuple[float, float] | None = None


class ProbePlan(BaseModel):
    """DFT 针床探针规划输出。"""

    schema_version: str = "1.0.0"
    project_name: str
    default_probe_type: str
    mirror_axis: Literal["x_center"] = "x_center"
    mirror_axis_x_mm: float
    alignment_strategy: Literal["mounting_holes", "corner_l_recess"]
    target_nets: list[str]
    probes: list[ProbeAssignment] = Field(default_factory=list)
    issues: list[ProbeIssue] = Field(default_factory=list)
    coverage_ratio: float
    min_inter_probe_distance_mm: float | None = None
    ok: bool
