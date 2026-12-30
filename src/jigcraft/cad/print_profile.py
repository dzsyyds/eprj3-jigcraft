"""3D 打印工艺参数配置（PrintProfile）：驱动最小壁厚、间隙、螺孔/热熔孔补偿与插头包胶余量。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PrintProfileSpec(BaseModel):
    """单个 3D 打印工艺/设备参数档位。"""

    id: str
    label: str
    min_wall_mm: float = Field(gt=0.0)
    recommended_wall_mm: float = Field(gt=0.0)
    clearance_mm: float = Field(ge=0.0)
    pcb_fit_mm: float = Field(ge=0.0)
    hole_compensation_mm: float = Field(ge=0.0)
    snap_tolerance_mm: float = Field(ge=0.0)
    overmold_clearance_mm: float = Field(ge=0.0)
    max_overhang_deg: float = Field(gt=0.0, le=90.0)


PRINT_PROFILES: dict[str, PrintProfileSpec] = {
    "custom": PrintProfileSpec(
        id="custom",
        label="自定义参数",
        min_wall_mm=1.2,
        recommended_wall_mm=2.2,
        clearance_mm=0.6,
        pcb_fit_mm=0.25,
        hole_compensation_mm=0.0,
        snap_tolerance_mm=0.25,
        overmold_clearance_mm=0.4,
        max_overhang_deg=45.0,
    ),
    "fdm_04": PrintProfileSpec(
        id="fdm_04",
        label="FDM 0.4mm 喷嘴 (PLA/PETG)",
        min_wall_mm=2.0,
        recommended_wall_mm=2.4,
        clearance_mm=0.6,
        pcb_fit_mm=0.30,
        hole_compensation_mm=0.25,
        snap_tolerance_mm=0.30,
        overmold_clearance_mm=0.5,
        max_overhang_deg=45.0,
    ),
    "jlc_sla": PrintProfileSpec(
        id="jlc_sla",
        label="嘉立创三维猴 SLA 光固化",
        min_wall_mm=1.4,
        recommended_wall_mm=1.8,
        clearance_mm=0.45,
        pcb_fit_mm=0.20,
        hole_compensation_mm=0.10,
        snap_tolerance_mm=0.20,
        overmold_clearance_mm=0.35,
        max_overhang_deg=35.0,
    ),
    "sls_nylon": PrintProfileSpec(
        id="sls_nylon",
        label="尼龙烧结 SLS (PA12)",
        min_wall_mm=1.6,
        recommended_wall_mm=2.0,
        clearance_mm=0.50,
        pcb_fit_mm=0.25,
        hole_compensation_mm=0.15,
        snap_tolerance_mm=0.25,
        overmold_clearance_mm=0.40,
        max_overhang_deg=60.0,
    ),
}


def get_print_profile(name: str) -> PrintProfileSpec:
    """按 ID 获取打印工艺档位（未知 ID 抛出 ValueError）。"""
    key = str(name or "custom").strip().lower()
    if key not in PRINT_PROFILES:
        valid = ", ".join(PRINT_PROFILES.keys())
        raise ValueError(f"unknown print_profile '{name}', expected one of: {valid}")
    return PRINT_PROFILES[key]


def list_print_profiles() -> list[dict[str, Any]]:
    """返回前端/API 可直接消费的打印工艺档位列表。"""
    return [spec.model_dump() for spec in PRINT_PROFILES.values()]


def resolve_print_settings(
    profile_name: str,
    wall_mm: float,
    clearance_mm: float,
    pcb_fit_mm: float,
) -> dict[str, Any]:
    """根据打印工艺档位解析生效的壁厚、装配间隙、孔径半径补偿与插头包胶余量。"""
    profile = get_print_profile(profile_name)
    eff_wall = float(wall_mm)
    eff_clearance = float(clearance_mm)
    eff_pcb_fit = float(pcb_fit_mm)
    enforced_wall = False
    enforced_pcb_fit = False

    if profile.id != "custom":
        if eff_wall < profile.min_wall_mm:
            eff_wall = profile.min_wall_mm
            enforced_wall = True
        if eff_pcb_fit < profile.pcb_fit_mm:
            eff_pcb_fit = profile.pcb_fit_mm
            enforced_pcb_fit = True

    return {
        "wall_mm": round(eff_wall, 3),
        "clearance_mm": round(eff_clearance, 3),
        "pcb_fit_mm": round(eff_pcb_fit, 3),
        "hole_comp_r_mm": round(profile.hole_compensation_mm * 0.5, 4),
        "hole_compensation_mm": round(profile.hole_compensation_mm, 3),
        "snap_tol_mm": round(profile.snap_tolerance_mm, 3),
        "overmold_clearance_mm": round(profile.overmold_clearance_mm, 3),
        "enforced_min_wall": enforced_wall,
        "enforced_min_pcb_fit": enforced_pcb_fit,
        "profile": profile.model_dump(),
    }
