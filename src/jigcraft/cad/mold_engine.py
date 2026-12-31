"""基于 manifold3d + trimesh 的任意 3D 外观掏空、合模切分与两片式翻模模具引擎。"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Literal

import manifold3d
import numpy as np
import trimesh
from pydantic import BaseModel, Field
from shapely.geometry import MultiPolygon, Point, Polygon as ShapelyPolygon, box as sbox
from shapely.ops import polylabel, unary_union

from jigcraft.cad.custom_recipe import CustomShellRecipe
from jigcraft.cad.interference import ClashRecord, MeshQuality
from jigcraft.eda.dut_audit import classify_connector, infer_connector_outward_normal
from jigcraft.ir.models import DutIR

_LED_RE = re.compile(r"LED|WS2812|SK6812|RGB|APA102", re.I)
_ROTARY_RE = re.compile(r"EC11|EC12|ROTARY|ENCODER|POT|RV09|KNOB", re.I)
_BUTTON_RE = re.compile(r"\b(SW|KEY|BTN|BUTTON|TACT|BOOT|RST|RESET)\b|TACT|SWITCH", re.I)
_DISPLAY_RE = re.compile(r"OLED|LCD|TFT|DISP|SCREEN|SSD1306|ST7789", re.I)

_EDGE_NORMALS: dict[str, tuple[float, float]] = {
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
    "bottom": (0.0, -1.0),
    "top": (0.0, 1.0),
}


class PortOpening(BaseModel):
    """边缘侧插接口开孔描述。"""

    designator: str
    edge: Literal["left", "right", "bottom", "top"]
    center_xy: tuple[float, float]
    width_mm: float
    height_mm: float
    z_bot_mm: float
    z_top_mm: float
    outward_normal: tuple[float, float]
    aligned: bool = True
    inferred_normal: tuple[float, float] | None = None
    setback_mm: float = 0.0
    connector_kind: str | None = None
    overmold_width_mm: float | None = None
    overmold_height_mm: float | None = None
    recess_depth_mm: float = 0.0


class LedFeature(BaseModel):
    """板载 LED 导光窗描述。"""

    designator: str
    x_mm: float
    y_mm: float
    z_top_mm: float
    radius_mm: float = 1.8


class SemanticFeature(BaseModel):
    """语义机电开窗/按键特征（显示屏视窗、轻触按键悬臂柱、旋钮轴孔等）。"""

    designator: str
    kind: Literal["display", "button", "rotary", "vent_grille"]
    action: Literal["window", "cantilever_key", "shaft_hole", "slot_array"]
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float
    z_top_mm: float


class FastenerSpec(BaseModel):
    """上下壳紧固结构参数与位置记录。"""

    kind: Literal["pin", "m2_insert", "m3_screw", "snap_fit"]
    locations_mm: list[tuple[float, float]] = Field(default_factory=list)
    hole_diameter_mm: float = 0.0
    boss_outer_diameter_mm: float = 0.0
    depth_mm: float = 0.0


class PcbFeatureSummary(BaseModel):
    """从 DutIR 提取的板级机电特征摘要。"""

    cx: float
    cy: float
    width_mm: float
    height_mm: float
    thickness_mm: float
    bbox_mm: tuple[float, float, float, float]
    max_top_h_mm: float
    max_bot_h_mm: float
    ports: list[PortOpening] = Field(default_factory=list)
    leds: list[LedFeature] = Field(default_factory=list)
    semantic_features: list[SemanticFeature] = Field(default_factory=list)
    mounting_hole_count: int = 0
    port_issues: list[str] = Field(default_factory=list)


class MoldBuildResult(BaseModel):
    """两片式翻模模具输出汇总。"""

    target: Literal["outer", "top", "bottom"]
    mold_mode: Literal["solid", "hollow"] = "solid"
    parting_z_mm: float
    mold_bottom_stl: str
    mold_top_stl: str
    mold_bottom_3mf: str
    mold_top_3mf: str
    mold_assembly_stl: str
    mold_bottom_watertight: bool
    mold_top_watertight: bool
    mold_bottom_volume_mm3: float
    mold_top_volume_mm3: float
    registration_keys_mm: list[tuple[float, float]] = Field(default_factory=list)
    sprue_xy_mm: tuple[float, float]
    vent_xys_mm: list[tuple[float, float]] = Field(default_factory=list)


class FormShellParams(BaseModel):
    """异形外壳与翻模模具生成参数配置。"""

    style: Literal["robot", "handheld", "puck", "custom", "open_frame", "sandwich"] = "robot"
    custom_recipe: CustomShellRecipe | None = None
    mesh_path: str | None = None
    mesh_up_axis: Literal["z", "y"] = "z"
    mesh_rotate_z_deg: float = 0.0
    auto_repair_mesh: bool = False
    wall_thickness_mm: float = 2.2
    clearance_mm: float = 0.6
    pcb_fit_mm: float = 0.25
    scale: float | None = None
    generate_mold: bool = False
    mold_target: Literal["outer", "top", "bottom"] = "outer"
    mold_type: Literal["silicone", "rigid"] = "silicone"
    mold_mode: Literal["solid", "hollow"] = "solid"
    mold_wall_mm: float = 8.0
    led_windows: bool = True
    allow_misaligned_ports: bool = False
    optimize_print_orientation: bool = True
    fastener_type: Literal["pin", "m2_insert", "m3_screw", "snap_fit"] = "pin"
    semantic_cutouts: bool = True
    vent_grille: bool = False
    auto_parting_z: bool = False
    draft_analysis: bool = True
    render_preview_png: bool = True
    render_exploded_png: bool = True
    min_draft_deg: float = 2.0
    export_hybrid_step: bool = False
    print_profile: Literal["custom", "fdm_04", "jlc_sla", "sls_nylon"] = "custom"
    plug_overmold_recess: bool = True
    header_top_cutouts: bool = True
    header_cutout_margin_mm: float = 0.9
    acrylic_faceplate: bool = False
    faceplate_thickness_mm: float = 2.0
    faceplate_tolerance_mm: float = 0.25
    cable_tie_anchors: bool = False
    # v0.8.0 产线级结构特征（全部默认关闭，按需显式开启）
    vent_grille_pro: bool = False
    vent_pattern: Literal["louver", "hex"] = "louver"
    led_light_tubes: bool = False
    light_tube_dia_mm: float = 2.4
    light_tube_lens_mm: float = 0.4
    engrave_depth_mm: float = 0.4
    top_engrave_text: str = ""
    logo_svg_polylines: list[list[tuple[float, float]]] | None = None
    battery_door: bool = False
    battery_door_width_mm: float = 32.0
    battery_door_height_mm: float = 22.0
    oring_seal_groove: bool = False
    oring_cs_mm: float = 1.5
    oring_compression_pct: float = 20.0


class FormShellResult(BaseModel):
    """异形外壳与翻模模具统一输出报告。"""

    ok: bool
    mode: Literal["parametric", "custom_mesh"]
    style_or_mesh: str
    scale_factor: float
    outer_extents_mm: tuple[float, float, float]
    parting_z_mm: float
    bottom_shell_stl: str
    top_shell_stl: str
    assembly_stl: str
    bottom_shell_3mf: str
    top_shell_3mf: str
    outer_master_stl: str
    bottom_shell_step: str | None = None
    top_shell_step: str | None = None
    assembly_step: str | None = None
    preview_png: str | None = None
    ports: list[PortOpening] = Field(default_factory=list)
    leds: list[LedFeature] = Field(default_factory=list)
    semantic_features: list[SemanticFeature] = Field(default_factory=list)
    fasteners: FastenerSpec | None = None
    alignment_pins_mm: list[tuple[float, float]] = Field(default_factory=list)
    parts: list[MeshQuality] = Field(default_factory=list)
    total_interference_volume_mm3: float = 0.0
    clashes: list[ClashRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    mold: MoldBuildResult | None = None
    dfam_orientations: list[dict] = Field(default_factory=list)
    draft_report: dict | None = None
    draft_heatmap_png: str | None = None
    hybrid_step_info: dict | None = None
    verification: dict | None = None
    battery_door_stl: str | None = None
    exploded_view_png: str | None = None
    mechanical_bom_md: str | None = None
    mechanical_bom_csv: str | None = None
    mechanical_bom: list[dict] = Field(default_factory=list)
    feature_meta: dict = Field(default_factory=dict)
    boolean_engine: str = "build123d"
    print_plate_3mf: str | None = None
    print_profile_meta: dict = Field(default_factory=dict)
    overmold_ports: list[dict] = Field(default_factory=list)
    header_cutouts: list[dict] = Field(default_factory=list)
    faceplate_dxf: str | None = None
    faceplate_svg: str | None = None
    faceplate_meta: dict = Field(default_factory=dict)


def manifold_boolean(
    meshes: list[trimesh.Trimesh],
    op: Literal["union", "difference", "intersection"] = "union",
) -> trimesh.Trimesh:
    """使用 manifold3d 执行快速水密网格布尔运算（自动修复输入法线与孔洞）。"""
    if not meshes:
        raise ValueError("manifold_boolean requires at least one mesh")
    prepared: list[trimesh.Trimesh] = []
    for raw in meshes:
        m = raw.copy()
        m.merge_vertices()
        trimesh.repair.fix_winding(m)
        trimesh.repair.fix_normals(m)
        if not m.is_watertight:
            trimesh.repair.fill_holes(m)
            trimesh.repair.fix_normals(m)
        prepared.append(m)
    if len(prepared) == 1:
        return prepared[0]
    if op == "union":
        res = trimesh.boolean.union(prepared, engine="manifold")
    elif op == "difference":
        res = trimesh.boolean.difference(prepared, engine="manifold")
    elif op == "intersection":
        res = trimesh.boolean.intersection(prepared, engine="manifold")
    else:
        raise ValueError(f"unsupported boolean op: {op}")
    if res is None or res.is_empty:
        return trimesh.Trimesh()
    trimesh.repair.fix_normals(res)
    return res


def trimesh_to_manifold(mesh: trimesh.Trimesh) -> manifold3d.Manifold:
    """将 Trimesh 修复并转换为有效的流形 Manifold 实体。"""
    m = mesh.copy()
    m.merge_vertices()
    trimesh.repair.fix_normals(m)
    if not m.is_watertight:
        trimesh.repair.fill_holes(m)
        trimesh.repair.fix_normals(m)

    def _to_mf(src: trimesh.Trimesh) -> manifold3d.Manifold:
        mm = manifold3d.Mesh(
            vert_properties=np.asarray(src.vertices, dtype=np.float32),
            tri_verts=np.asarray(src.faces, dtype=np.uint32),
        )
        mm.merge()
        return manifold3d.Manifold(mm)

    mf = _to_mf(m)
    if not mf.is_empty() and mf.volume() > 0.0:
        return mf

    # 体素重网格化兜底一次，修复严重自交或非流形网格
    ext = m.bounds[1] - m.bounds[0]
    pitch = max(0.2, float(np.max(ext)) / 72.0)
    try:
        vox = m.voxelized(pitch=pitch).fill()
        remeshed = vox.marching_cubes
        remeshed.apply_scale(pitch)
        remeshed.apply_translation(m.bounds[0])
        remeshed.merge_vertices()
        trimesh.repair.fix_normals(remeshed)
        mf2 = _to_mf(remeshed)
        if not mf2.is_empty() and mf2.volume() > 0.0:
            return mf2
    except Exception:
        pass

    raise ValueError(f"输入网格无法转换为有效流形实体 (watertight={m.is_watertight}, status={mf.status()})")


def manifold_to_trimesh(mf: manifold3d.Manifold) -> trimesh.Trimesh:
    """将 Manifold 转换回 Trimesh 网格。"""
    m = mf.to_mesh()
    verts = np.asarray(m.vert_properties[:, :3], dtype=np.float64)
    faces = np.asarray(m.tri_verts, dtype=np.int64)
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def _load_single_mesh(
    mesh_path: str | Path,
    up_axis: Literal["z", "y"] = "z",
    auto_repair: bool = False,
) -> tuple[trimesh.Trimesh, list[str]]:
    loaded = trimesh.load(str(mesh_path))
    if isinstance(loaded, trimesh.Scene):
        geoms = [
            g
            for g in loaded.dump(concatenate=False)
            if isinstance(g, trimesh.Trimesh) and len(g.faces) > 0
        ]
        if not geoms:
            raise ValueError(f"3D 文件不包含有效三角网格: {mesh_path}")
        mesh = trimesh.util.concatenate(geoms)
    elif isinstance(loaded, trimesh.Trimesh) and len(loaded.faces) > 0:
        mesh = loaded.copy()
    else:
        raise ValueError(f"无法读取有效三角网格: {mesh_path}")

    if up_axis == "y":
        mesh.apply_transform(trimesh.transformations.rotation_matrix(math.pi * 0.5, [1.0, 0.0, 0.0]))

    warnings: list[str] = []
    if not mesh.is_watertight:
        if not auto_repair:
            raise ValueError(
                f"输入网格 {Path(mesh_path).name} 非水密（存在破面或开放边）；请修复模型或显式开启 --auto-repair-mesh"
            )
        orig_bounds = mesh.bounds.copy()
        mesh.merge_vertices()
        trimesh.repair.fill_holes(mesh)
        trimesh.repair.fix_normals(mesh)
        method = "fill_holes"
        if not mesh.is_watertight:
            ext = orig_bounds[1] - orig_bounds[0]
            pitch = max(0.15, float(np.max(ext)) / 64.0)
            vox = mesh.voxelized(pitch=pitch).fill()
            remeshed = vox.marching_cubes
            remeshed.apply_scale(pitch)
            remeshed.apply_translation(orig_bounds[0])
            remeshed.merge_vertices()
            trimesh.repair.fix_normals(remeshed)
            mesh = remeshed
            method = "voxel_remesh"
        if not mesh.is_watertight:
            raise ValueError(f"自动修复后仍非水密，无法抽壳: {mesh_path}")
        warnings.append(f"外部网格非水密，已通过 {method} 自动修复")

    return mesh, warnings


def extract_pcb_features(dut_ir: DutIR) -> PcbFeatureSummary:
    """从 DutIR 提取板框中心、器件最大高度、侧插接口开孔与 LED 位置。"""
    min_x, min_y, max_x, max_y = dut_ir.outline.bbox_mm
    cx = (min_x + max_x) * 0.5
    cy = (min_y + max_y) * 0.5
    pcb_t = float(dut_ir.outline.thickness_mm)

    top_hs = [c.height_mm for c in dut_ir.components if c.side == "top" and c.height_mm > 0]
    bot_hs = [c.height_mm for c in dut_ir.components if c.side == "bottom" and c.height_mm > 0]
    max_top_h = max([2.0, *top_hs])
    max_bot_h = max([0.0, *bot_hs])

    ports: list[PortOpening] = []
    leds: list[LedFeature] = []
    port_issues: list[str] = []

    for comp in dut_ir.components:
        if comp.side == "top" and comp.semantic_override != "ignore":
            text = f"{comp.footprint} {comp.name}".strip()
            if _LED_RE.search(text) or comp.designator.upper().startswith("LED"):
                leds.append(
                    LedFeature(
                        designator=comp.designator or f"LED{len(leds) + 1}",
                        x_mm=round(float(comp.x_mm), 4),
                        y_mm=round(float(comp.y_mm), 4),
                        z_top_mm=round(pcb_t + float(comp.height_mm), 4),
                        radius_mm=1.8,
                    )
                )

        if comp.bbox_mm is None:
            continue
        if classify_connector(comp.footprint, comp.name, comp.designator) != "side_entry":
            continue

        bx0, by0, bx1, by1 = comp.bbox_mm
        dists: dict[Literal["left", "right", "bottom", "top"], float] = {
            "left": abs(bx0 - min_x),
            "right": abs(max_x - bx1),
            "bottom": abs(by0 - min_y),
            "top": abs(max_y - by1),
        }
        nearest_edge, edge_dist = min(dists.items(), key=lambda kv: kv[1])
        if edge_dist > 6.0:
            continue

        # 开孔方向一律吸附到板边法线（轴对齐），杜绝斜切隧道；
        # 焊盘推断的插口朝向仅用于选边与一致性校验。
        inferred = infer_connector_outward_normal(comp, dut_ir.pads)
        aligned = True
        if inferred is not None:
            best_edge = max(
                _EDGE_NORMALS,
                key=lambda e: inferred[0] * _EDGE_NORMALS[e][0] + inferred[1] * _EDGE_NORMALS[e][1],
            )
            best_dot = inferred[0] * _EDGE_NORMALS[best_edge][0] + inferred[1] * _EDGE_NORMALS[best_edge][1]
            if best_edge != nearest_edge and dists[best_edge] <= 6.0 and best_dot >= 0.7:
                nearest_edge = best_edge
                edge_dist = dists[best_edge]
            elif best_edge != nearest_edge or best_dot < 0.7:
                aligned = False
                port_issues.append(
                    f"{comp.designator} 插口朝向 ({inferred[0]:.2f},{inferred[1]:.2f}) 指向 {best_edge} 边"
                    f"（距板边 {dists[best_edge]:.1f}mm），与最近板边 {nearest_edge} 不一致："
                    "插头无法从外壳开孔插入，请先修正 PCB 器件旋转/位置"
                )
        normal = _EDGE_NORMALS[nearest_edge]

        if nearest_edge in ("left", "right"):
            span = max(3.0, by1 - by0) + 1.6
            pcx = min_x if nearest_edge == "left" else max_x
            pcy = (by0 + by1) * 0.5
        else:
            span = max(3.0, bx1 - bx0) + 1.6
            pcx = (bx0 + bx1) * 0.5
            pcy = min_y if nearest_edge == "bottom" else max_y

        h = max(3.2, float(comp.height_mm) + 1.2)
        if comp.side == "top":
            z_bot = pcb_t - 0.3
            z_top = pcb_t + h
        else:
            z_bot = -h
            z_top = 0.3

        from jigcraft.cad.port_overmold import (
            classify_port_connector_kind,
            compute_overmold_dimensions,
        )

        ckind = classify_port_connector_kind(comp.footprint, comp.name, comp.designator)
        om_w: float | None = None
        om_h: float | None = None
        om_depth = 0.0
        if ckind is not None:
            om_dims = compute_overmold_dimensions(ckind, span, z_top - z_bot)
            om_w = float(om_dims["width_mm"])
            om_h = float(om_dims["height_mm"])
            om_depth = float(om_dims["recess_depth_mm"])

        ports.append(
            PortOpening(
                designator=comp.designator or f"PORT{len(ports) + 1}",
                edge=nearest_edge,
                center_xy=(round(pcx, 4), round(pcy, 4)),
                width_mm=round(span, 3),
                height_mm=round(z_top - z_bot, 3),
                z_bot_mm=round(z_bot, 3),
                z_top_mm=round(z_top, 3),
                outward_normal=(round(normal[0], 4), round(normal[1], 4)),
                aligned=aligned,
                inferred_normal=(
                    (round(inferred[0], 4), round(inferred[1], 4)) if inferred is not None else None
                ),
                setback_mm=round(edge_dist, 3),
                connector_kind=ckind,
                overmold_width_mm=om_w,
                overmold_height_mm=om_h,
                recess_depth_mm=om_depth,
            )
        )

    port_designators = {p.designator for p in ports}
    semantic_features: list[SemanticFeature] = []
    for comp in dut_ir.components:
        if comp.side != "top" or comp.designator in port_designators or comp.semantic_override == "ignore":
            continue
        text = f"{comp.designator} {comp.footprint} {comp.name}".strip()
        if comp.bbox_mm is not None:
            bx0, by0, bx1, by1 = comp.bbox_mm
            sw = max(2.4, float(bx1 - bx0))
            sh = max(2.4, float(by1 - by0))
            sx = (bx0 + bx1) * 0.5
            sy = (by0 + by1) * 0.5
        else:
            sw, sh = 6.0, 6.0
            sx, sy = float(comp.x_mm), float(comp.y_mm)
        sem_ov = comp.semantic_override
        if sem_ov == "display" or (sem_ov == "auto" and _DISPLAY_RE.search(text)):
            semantic_features.append(
                SemanticFeature(
                    designator=comp.designator or f"DISP{len(semantic_features) + 1}",
                    kind="display",
                    action="window",
                    x_mm=round(sx, 4),
                    y_mm=round(sy, 4),
                    width_mm=round(sw, 3),
                    height_mm=round(sh, 3),
                    z_top_mm=round(pcb_t + float(comp.height_mm), 4),
                )
            )
        elif sem_ov == "rotary" or (sem_ov == "auto" and _ROTARY_RE.search(text)):
            semantic_features.append(
                SemanticFeature(
                    designator=comp.designator or f"ENC{len(semantic_features) + 1}",
                    kind="rotary",
                    action="shaft_hole",
                    x_mm=round(sx, 4),
                    y_mm=round(sy, 4),
                    width_mm=round(max(7.6, min(sw, 14.0)), 3),
                    height_mm=round(max(7.6, min(sh, 14.0)), 3),
                    z_top_mm=round(pcb_t + float(comp.height_mm), 4),
                )
            )
        elif sem_ov == "button" or (sem_ov == "auto" and _BUTTON_RE.search(text)):
            semantic_features.append(
                SemanticFeature(
                    designator=comp.designator or f"BTN{len(semantic_features) + 1}",
                    kind="button",
                    action="cantilever_key",
                    x_mm=round(sx, 4),
                    y_mm=round(sy, 4),
                    width_mm=round(min(sw, 9.0), 3),
                    height_mm=round(min(sh, 9.0), 3),
                    z_top_mm=round(pcb_t + float(comp.height_mm), 4),
                )
            )

    return PcbFeatureSummary(
        cx=round(cx, 4),
        cy=round(cy, 4),
        width_mm=round(dut_ir.outline.width_mm, 4),
        height_mm=round(dut_ir.outline.height_mm, 4),
        thickness_mm=round(pcb_t, 4),
        bbox_mm=dut_ir.outline.bbox_mm,
        max_top_h_mm=round(max_top_h, 4),
        max_bot_h_mm=round(max_bot_h, 4),
        ports=ports,
        leds=leds,
        semantic_features=semantic_features,
        mounting_hole_count=len(dut_ir.mounting_holes),
        port_issues=port_issues,
    )


def _shapely_poly_to_manifold(poly: ShapelyPolygon, z_bot: float, z_top: float) -> manifold3d.Manifold:
    m = trimesh.creation.extrude_polygon(poly, height=max(0.2, z_top - z_bot))
    m.apply_translation([0.0, 0.0, z_bot])
    return trimesh_to_manifold(m)


def _build_pcb_keepout_manifold(dut_ir: DutIR, feat: PcbFeatureSummary, params: FormShellParams) -> manifold3d.Manifold:
    """构建严格包含 PCB 本体与全部器件封装的 3D 避让实体，用于保证 0 干涉。"""
    poly = ShapelyPolygon(dut_ir.outline.points_mm)
    if not poly.is_valid:
        poly = poly.buffer(0)
    fit_poly = poly.buffer(params.pcb_fit_mm)
    solids: list[manifold3d.Manifold] = [
        _shapely_poly_to_manifold(fit_poly, -0.15, feat.thickness_mm + 0.15)
    ]

    for comp in dut_ir.components:
        if comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        sx = max(0.4, (bx1 - bx0) + 0.7)
        sy = max(0.4, (by1 - by0) + 0.7)
        cx = (bx0 + bx1) * 0.5
        cy = (by0 + by1) * 0.5
        if comp.side == "top":
            z0 = feat.thickness_mm - 0.1
            z1 = feat.thickness_mm + comp.height_mm + params.clearance_mm
        else:
            z0 = -(comp.height_mm + params.clearance_mm)
            z1 = 0.1
        sz = max(0.3, z1 - z0)
        box = manifold3d.Manifold.cube([sx, sy, sz], center=True).translate([cx, cy, (z0 + z1) * 0.5])
        solids.append(box)

    return manifold3d.Manifold.batch_boolean(solids, manifold3d.OpType.Add)


def _largest_poly(geom: object) -> ShapelyPolygon | None:
    if isinstance(geom, ShapelyPolygon):
        return geom if not geom.is_empty else None
    if isinstance(geom, MultiPolygon):
        polys = [g for g in geom.geoms if not g.is_empty]
        return max(polys, key=lambda g: g.area) if polys else None
    geoms = getattr(geom, "geoms", None)
    if geoms is not None:
        polys = [g for g in geoms if isinstance(g, ShapelyPolygon) and not g.is_empty]
        return max(polys, key=lambda g: g.area) if polys else None
    return None


def _slice_world_polys(mf: manifold3d.Manifold, z: float) -> list[ShapelyPolygon]:
    mesh = manifold_to_trimesh(mf)
    slice_2d = mesh.section(plane_origin=[0.0, 0.0, z], plane_normal=[0.0, 0.0, 1.0])
    if slice_2d is None:
        return []
    planar, to_3d = slice_2d.to_2D()
    out: list[ShapelyPolygon] = []
    for p in planar.polygons_full:
        if p.is_empty:
            continue
        ext = [tuple((to_3d @ np.array([x, y, 0.0, 1.0]))[:2]) for x, y in p.exterior.coords]
        holes = [
            [tuple((to_3d @ np.array([x, y, 0.0, 1.0]))[:2]) for x, y in r.coords]
            for r in p.interiors
        ]
        wp = ShapelyPolygon(ext, holes).buffer(0)
        if not wp.is_empty and wp.area > 0.2:
            out.append(wp)
    return out


def _compute_wall_pins(
    bottom_mf: manifold3d.Manifold,
    top_mf: manifold3d.Manifold,
    z_split: float,
    max_pins: int = 4,
) -> tuple[list[tuple[float, float]], float]:
    """在上下壳分型面共同实体壁截面上采样互锁定位销坐标与销半径。"""
    try:
        bot_polys = _slice_world_polys(bottom_mf, z_split - 0.25)
        top_polys = _slice_world_polys(top_mf, z_split + 0.25)
        if not bot_polys or not top_polys:
            return [], 0.85

        wall_overlap = unary_union(bot_polys).intersection(unary_union(top_polys)).buffer(0)
        if wall_overlap.is_empty or wall_overlap.area < 1.0:
            return [], 0.85

        for erode_mm, pin_r in ((1.15, 0.85), (0.90, 0.70), (0.65, 0.55)):
            eroded = wall_overlap.buffer(-erode_mm)
            if eroded.is_empty or eroded.area < 1.0:
                continue

            bx0, by0, bx1, by1 = eroded.bounds
            midx, midy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
            quads = [
                sbox(bx0, midy, midx, by1),  # NW
                sbox(midx, midy, bx1, by1),  # NE
                sbox(midx, by0, bx1, midy),  # SE
                sbox(bx0, by0, midx, midy),  # SW
            ]

            pts: list[tuple[float, float]] = []
            for q in quads:
                qp = _largest_poly(eroded.intersection(q))
                if qp is None or qp.area < 0.5:
                    continue
                try:
                    c2 = polylabel(qp, tolerance=0.2)
                except Exception:
                    c2 = qp.representative_point()
                wx, wy = float(c2.x), float(c2.y)
                if all(math.hypot(wx - ox, wy - oy) >= 8.0 for ox, oy in pts):
                    pts.append((round(wx, 3), round(wy, 3)))
                if len(pts) >= max_pins:
                    return pts, pin_r

            if len(pts) < 2:
                sub_polys = (
                    list(eroded.geoms)
                    if isinstance(eroded, MultiPolygon)
                    else ([eroded] if isinstance(eroded, ShapelyPolygon) else [])
                )
                for sp in sorted(sub_polys, key=lambda g: g.area, reverse=True):
                    if sp.area < 0.5:
                        continue
                    try:
                        c2 = polylabel(sp, tolerance=0.2)
                    except Exception:
                        c2 = sp.representative_point()
                    wx, wy = float(c2.x), float(c2.y)
                    if all(math.hypot(wx - ox, wy - oy) >= 8.0 for ox, oy in pts):
                        pts.append((round(wx, 3), round(wy, 3)))
                    if len(pts) >= max_pins:
                        return pts, pin_r

            if pts:
                return pts, pin_r
        return [], 0.85
    except Exception:
        return [], 0.85


def build_two_part_mold(
    master_mesh: trimesh.Trimesh,
    output_dir: str | Path,
    *,
    target: Literal["outer", "top", "bottom"] = "outer",
    mold_wall_mm: float = 8.0,
    parting_z_mm: float | None = None,
    mold_mode: Literal["solid", "hollow"] = "solid",
) -> MoldBuildResult:
    """围绕目标实体自动生成带定位半球销、浇口与排气孔的两片式翻模模具（支持 solid 外型/hollow 型腔+型芯）。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    master_mf = trimesh_to_manifold(master_mesh)
    bmin_x, bmin_y, bmin_z, bmax_x, bmax_y, bmax_z = master_mf.bounding_box()
    dx = bmax_x - bmin_x
    dy = bmax_y - bmin_y
    dz = bmax_z - bmin_z
    cx = (bmin_x + bmax_x) * 0.5
    cy = (bmin_y + bmax_y) * 0.5

    w = max(4.0, float(mold_wall_mm))
    if mold_mode == "hollow" and parting_z_mm is None:
        if target == "top":
            z_part = bmin_z + 0.15
        elif target == "bottom":
            z_part = bmax_z - 0.15
        else:
            z_part = (bmin_z + bmax_z) * 0.5
    else:
        z_part = float(parting_z_mm) if parting_z_mm is not None else (bmin_z + bmax_z) * 0.5
    # 确保分型面严格位于模具高度内部
    z_part = max(bmin_z + 0.15, min(bmax_z - 0.15, z_part))

    m_min_x = bmin_x - w
    m_max_x = bmax_x + w
    m_min_y = bmin_y - w
    m_max_y = bmax_y + w
    m_min_z = bmin_z - w
    m_max_z = bmax_z + w
    mdx, mdy, mdz = m_max_x - m_min_x, m_max_y - m_min_y, m_max_z - m_min_z

    mold_block = manifold3d.Manifold.cube([mdx, mdy, mdz], center=False).translate([m_min_x, m_min_y, m_min_z])
    cavity_block = mold_block - master_mf

    span_xy = max(mdx, mdy) + 20.0
    top_cutter = manifold3d.Manifold.cube([span_xy, span_xy, mdz + 20.0], center=False).translate(
        [m_min_x - 10.0, m_min_y - 10.0, z_part]
    )
    bot_cutter = manifold3d.Manifold.cube([span_xy, span_xy, mdz + 20.0], center=False).translate(
        [m_min_x - 10.0, m_min_y - 10.0, z_part - (mdz + 20.0)]
    )

    mold_top = cavity_block ^ top_cutter
    mold_bottom = cavity_block ^ bot_cutter

    # 四角半球形合模定位键（下模凸起，上模凹槽）
    key_offset = max(3.5, w * 0.5)
    reg_keys = [
        (round(m_min_x + key_offset, 3), round(m_min_y + key_offset, 3)),
        (round(m_max_x - key_offset, 3), round(m_min_y + key_offset, 3)),
        (round(m_max_x - key_offset, 3), round(m_max_y - key_offset, 3)),
        (round(m_min_x + key_offset, 3), round(m_max_y - key_offset, 3)),
    ]
    key_r = min(3.0, w * 0.36)
    pins_add: list[manifold3d.Manifold] = []
    pins_sub: list[manifold3d.Manifold] = []
    for kx, ky in reg_keys:
        pins_add.append(manifold3d.Manifold.sphere(key_r, 24).translate([kx, ky, z_part]))
        pins_sub.append(manifold3d.Manifold.sphere(key_r + 0.25, 24).translate([kx, ky, z_part]))

    mold_bottom = mold_bottom + manifold3d.Manifold.batch_boolean(pins_add, manifold3d.OpType.Add)
    # 保证上模下底仍不超出下界，并用 top_cutter 修剪下模底外延仅保留凸起半球（自然在 z_part 以上）
    mold_top = mold_top - manifold3d.Manifold.batch_boolean(pins_sub, manifold3d.OpType.Add)

    # 顶模中心锥形浇口 + 2 个对角排气孔（射线验证必须落入型腔 z > z_part + 0.3）
    def _hits_upper_cavity(px: float, py: float) -> bool:
        locs, _, _ = master_mesh.ray.intersects_location(
            np.array([[px, py, bmax_z + 5.0]]),
            np.array([[0.0, 0.0, -1.0]]),
            multiple_hits=False,
        )
        return len(locs) > 0 and float(locs[0][2]) > z_part + 0.3

    sprue_x, sprue_y = cx, cy
    if not _hits_upper_cavity(sprue_x, sprue_y):
        fc = master_mesh.triangles_center
        upper_idx = int(np.argmax(fc[:, 2]))
        sprue_x, sprue_y = float(fc[upper_idx, 0]), float(fc[upper_idx, 1])

    sprue_z0 = min(bmax_z - 1.0, z_part + 0.5)
    sprue_h = (m_max_z + 1.0) - sprue_z0
    sprue_cone = manifold3d.Manifold.cylinder(
        sprue_h, 2.25, 5.0, 32
    ).translate([sprue_x, sprue_y, sprue_z0])

    raw_vents = [
        (bmin_x + dx * 0.18, bmin_y + dy * 0.18),
        (bmax_x - dx * 0.18, bmax_y - dy * 0.18),
    ]
    vent_xys: list[tuple[float, float]] = []
    for cand_x, cand_y in raw_vents:
        chosen: tuple[float, float] | None = None
        for alpha in (0.0, 0.25, 0.4, 0.55, 0.7):
            vx = cand_x + alpha * (sprue_x - cand_x)
            vy = cand_y + alpha * (sprue_y - cand_y)
            if _hits_upper_cavity(vx, vy) and math.hypot(vx - sprue_x, vy - sprue_y) >= 6.0:
                chosen = (round(vx, 3), round(vy, 3))
                break
        if chosen is not None:
            vent_xys.append(chosen)

    cut_solids = [sprue_cone]
    for vx, vy in vent_xys:
        vent = manifold3d.Manifold.cylinder(
            sprue_h, 1.0, 1.2, 20
        ).translate([vx, vy, sprue_z0])
        cut_solids.append(vent)

    mold_top = mold_top - manifold3d.Manifold.batch_boolean(cut_solids, manifold3d.OpType.Add)

    mb_mesh = manifold_to_trimesh(mold_bottom)
    mt_mesh = manifold_to_trimesh(mold_top)
    # 装配预览图里将上模抬高 6mm 展示分模腔体与定位销
    mt_lifted = mt_mesh.copy()
    mt_lifted.apply_translation([0.0, 0.0, 6.0])
    asm_mesh = trimesh.util.concatenate([mb_mesh, mt_lifted])

    mb_stl = out_dir / "mold_bottom.stl"
    mt_stl = out_dir / "mold_top.stl"
    mb_3mf = out_dir / "mold_bottom.3mf"
    mt_3mf = out_dir / "mold_top.3mf"
    asm_stl = out_dir / "mold_assembly.stl"

    mb_mesh.export(str(mb_stl))
    mt_mesh.export(str(mt_stl))
    mb_mesh.export(str(mb_3mf), file_type="3mf")
    mt_mesh.export(str(mt_3mf), file_type="3mf")
    asm_mesh.export(str(asm_stl))

    return MoldBuildResult(
        target=target,
        mold_mode=mold_mode,
        parting_z_mm=round(z_part, 3),
        mold_bottom_stl=str(mb_stl),
        mold_top_stl=str(mt_stl),
        mold_bottom_3mf=str(mb_3mf),
        mold_top_3mf=str(mt_3mf),
        mold_assembly_stl=str(asm_stl),
        mold_bottom_watertight=bool(mb_mesh.is_watertight),
        mold_top_watertight=bool(mt_mesh.is_watertight),
        mold_bottom_volume_mm3=round(abs(float(mb_mesh.volume)), 2),
        mold_top_volume_mm3=round(abs(float(mt_mesh.volume)), 2),
        registration_keys_mm=reg_keys,
        sprue_xy_mm=(round(sprue_x, 3), round(sprue_y, 3)),
        vent_xys_mm=vent_xys,
    )


def build_mesh_enclosure(
    dut_ir: DutIR,
    mesh_path: str | Path,
    output_dir: str | Path,
    params: FormShellParams,
) -> FormShellResult:
    """将任意外部 3D 网格自动缩放到包络 PCB、抽壳掏空、开端口、合模切分并生成外壳。"""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    feat = extract_pcb_features(dut_ir)
    raw_mesh, mesh_warnings = _load_single_mesh(
        mesh_path,
        up_axis=params.mesh_up_axis,
        auto_repair=params.auto_repair_mesh,
    )
    mf = trimesh_to_manifold(raw_mesh)
    if abs(float(params.mesh_rotate_z_deg)) > 1e-3:
        mf = mf.rotate([0.0, 0.0, float(params.mesh_rotate_z_deg)])

    bmin_x, bmin_y, bmin_z, bmax_x, bmax_y, bmax_z = mf.bounding_box()
    raw_dx = max(1e-3, bmax_x - bmin_x)
    raw_dy = max(1e-3, bmax_y - bmin_y)
    raw_dz = max(1e-3, bmax_z - bmin_z)

    bot_clear = max(1.0, feat.max_bot_h_mm + params.clearance_mm)
    top_clear = max(2.4, feat.max_top_h_mm + params.clearance_mm)
    wall = max(1.4, float(params.wall_thickness_mm))

    req_x = feat.width_mm + 2.0 * (params.pcb_fit_mm + wall + 2.5)
    req_y = feat.height_mm + 2.0 * (params.pcb_fit_mm + wall + 2.5)
    req_z = bot_clear + feat.thickness_mm + top_clear + 2.0 * wall + 2.5

    if params.scale is not None and params.scale > 0:
        scale_factor = float(params.scale)
    else:
        # 留足外廓曲线/锥度余量，避免椭圆/机器人造型边角削穿
        scale_factor = max(
            (req_x * 1.35) / raw_dx,
            (req_y * 1.35) / raw_dy,
            (req_z * 1.30) / raw_dz,
        )

    # 先平移使网格局部中心在原点，再缩放并对齐到 PCB 坐标系
    raw_cx = (bmin_x + bmax_x) * 0.5
    raw_cy = (bmin_y + bmax_y) * 0.5
    raw_cz = (bmin_z + bmax_z) * 0.5

    z_split = feat.thickness_mm
    pcb_mid_z = (top_clear - bot_clear) * 0.5

    outer_mf = (
        mf.translate([-raw_cx, -raw_cy, -raw_cz])
        .scale([scale_factor, scale_factor, scale_factor])
        .translate([feat.cx, feat.cy, pcb_mid_z])
    )

    omin_x, omin_y, omin_z, omax_x, omax_y, omax_z = outer_mf.bounding_box()
    odx = omax_x - omin_x
    ody = omax_y - omin_y
    odz = omax_z - omin_z

    # 若顶部或底部余量不足，整体轻微 Z 平移保障壁厚
    need_z_bot = -bot_clear - wall - 0.5
    need_z_top = feat.thickness_mm + top_clear + wall + 0.5
    if omin_z > need_z_bot:
        dz_shift = need_z_bot - omin_z
        outer_mf = outer_mf.translate([0.0, 0.0, dz_shift])
        omin_z += dz_shift
        omax_z += dz_shift
    elif omax_z < need_z_top:
        dz_shift = need_z_top - omax_z
        outer_mf = outer_mf.translate([0.0, 0.0, dz_shift])
        omin_z += dz_shift
        omax_z += dz_shift

    outer_master_mesh = manifold_to_trimesh(outer_mf)
    outer_master_stl = out_dir / "outer_master.stl"
    outer_master_mesh.export(str(outer_master_stl))

    # 抽壳：向内缩放生成内腔并与 PCB/器件让位实体求并集后一次性挖空
    sx_in = max(0.40, min(0.92, 1.0 - (2.0 * wall) / max(odx, 1.0)))
    sy_in = max(0.40, min(0.92, 1.0 - (2.0 * wall) / max(ody, 1.0)))
    sz_in = max(0.40, min(0.92, 1.0 - (2.0 * wall) / max(odz, 1.0)))
    ocx = (omin_x + omax_x) * 0.5
    ocy = (omin_y + omax_y) * 0.5
    ocz = (omin_z + omax_z) * 0.5

    # 真正的等距内偏置（形态学腐蚀）：壁厚处处 >= wall，避免缩放内缩造成的薄壁/穿孔
    inner_void = outer_mf.minkowski_difference(manifold3d.Manifold.sphere(wall, 16))
    if inner_void.is_empty() or float(inner_void.volume()) < 50.0:
        inner_void = (
            outer_mf.translate([-ocx, -ocy, -ocz])
            .scale([sx_in, sy_in, sz_in])
            .translate([ocx, ocy, ocz])
        )
    keepout_mf = _build_pcb_keepout_manifold(dut_ir, feat, params)

    # 在底壳四角添加内部支撑托台（被 outer_mf 裁切以防穿出外壳）
    d_min_x, d_min_y, d_max_x, d_max_y = feat.bbox_mm
    cradle_boxes: list[manifold3d.Manifold] = []
    cradle_h = max(2.0, -omin_z)
    for sx in (d_min_x + 2.5, d_max_x - 2.5):
        for sy in (d_min_y + 2.5, d_max_y - 2.5):
            cradle_boxes.append(
                manifold3d.Manifold.cube([5.0, 5.0, cradle_h], center=False).translate(
                    [sx - 2.5, sy - 2.5, -cradle_h]
                )
            )
    cradle_mf = manifold3d.Manifold.batch_boolean(cradle_boxes, manifold3d.OpType.Add) ^ outer_mf

    shell_mf = (outer_mf - inner_void) + cradle_mf

    # 减去精确 PCB + 器件避让实体
    shell_mf = shell_mf - keepout_mf

    # 减去侧插接口开孔隧道（Type-C / 开关）与 LED 导光窗
    cutouts: list[manifold3d.Manifold] = []
    tunnel_len = max(odx, ody) + 30.0
    for port in feat.ports:
        px, py = port.center_xy
        nx, ny = port.outward_normal
        ang = math.degrees(math.atan2(ny, nx))
        pz0 = port.z_bot_mm
        pz1 = port.z_top_mm
        # 隧道沿 +X 构建后旋转到 outward_normal，并从内部向外延伸贯穿外壳
        in_depth = max(2.5, port.setback_mm + 1.5)
        t_box = (
            manifold3d.Manifold.cube([tunnel_len, port.width_mm, max(2.4, pz1 - pz0)], center=False)
            .translate([-in_depth, -port.width_mm * 0.5, pz0])
            .rotate([0.0, 0.0, ang])
            .translate([px, py, 0.0])
        )
        cutouts.append(t_box)

    if params.led_windows and feat.leds:
        led_h = (omax_z + 10.0) - feat.thickness_mm
        for led in feat.leds:
            cutouts.append(
                manifold3d.Manifold.cylinder(
                    max(4.0, led_h),
                    led.radius_mm,
                    led.radius_mm,
                    24,
                ).translate([led.x_mm, led.y_mm, feat.thickness_mm + 0.2])
            )

    if params.semantic_cutouts and feat.semantic_features:
        top_cut_h = max(4.0, (omax_z + 10.0) - (feat.thickness_mm + 0.5))
        for sf in feat.semantic_features:
            if sf.kind == "display":
                cutouts.append(
                    manifold3d.Manifold.cube(
                        [sf.width_mm + 0.6, sf.height_mm + 0.6, top_cut_h], center=False
                    ).translate(
                        [
                            sf.x_mm - (sf.width_mm + 0.6) * 0.5,
                            sf.y_mm - (sf.height_mm + 0.6) * 0.5,
                            feat.thickness_mm + 0.5,
                        ]
                    )
                )
            elif sf.kind == "button":
                br = max(2.2, min(sf.width_mm, sf.height_mm) * 0.45)
                cutouts.append(
                    manifold3d.Manifold.cylinder(top_cut_h, br, br, 24).translate(
                        [sf.x_mm, sf.y_mm, feat.thickness_mm + 0.5]
                    )
                )

    if params.vent_grille:
        vent_len = min(14.0, max(6.0, feat.width_mm * 0.35))
        vent_w = 1.6
        vent_pitch = 3.6
        vx, vy = feat.cx, feat.cy
        if any(
            abs(sf.x_mm - vx) < vent_len * 0.6 and abs(sf.y_mm - vy) < 6.0
            for sf in feat.semantic_features
        ):
            vy = feat.cy + min(10.0, feat.height_mm * 0.28)
        top_cut_h = max(4.0, (omax_z + 10.0) - (feat.thickness_mm + 0.5))
        for i in (-1, 0, 1):
            cutouts.append(
                manifold3d.Manifold.cube([vent_len, vent_w, top_cut_h], center=False).translate(
                    [vx - vent_len * 0.5, vy + i * vent_pitch - vent_w * 0.5, feat.thickness_mm + 0.5]
                )
            )

    if cutouts:
        shell_mf = shell_mf - manifold3d.Manifold.batch_boolean(cutouts, manifold3d.OpType.Add)

    # 沿分型面 z_split 拆分为下壳与上壳
    span_xy = max(odx, ody) + 40.0
    span_z = odz + 40.0
    top_half = manifold3d.Manifold.cube([span_xy, span_xy, span_z], center=False).translate(
        [omin_x - 20.0, omin_y - 20.0, z_split]
    )
    bot_half = manifold3d.Manifold.cube([span_xy, span_xy, span_z], center=False).translate(
        [omin_x - 20.0, omin_y - 20.0, z_split - span_z]
    )

    bottom_mf = shell_mf ^ bot_half
    top_mf = shell_mf ^ top_half

    # 在壳壁分型面采样位置添加紧固结构（pin / m2_insert / m3_screw / snap_fit）
    pins, pin_r = _compute_wall_pins(bottom_mf, top_mf, z_split, max_pins=4)
    fastener_spec: FastenerSpec | None = None
    if pins:
        fk = params.fastener_type
        if fk == "m2_insert":
            boss_r, pilot_r, pilot_d, clr_r = 2.8, 1.6, 4.8, 1.15
            bot_bosses = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(6.0, boss_r, boss_r, 24).translate([px, py, z_split - 6.0]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            top_bosses = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(4.5, boss_r, boss_r, 24).translate([px, py, z_split]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            bot_holes = [
                manifold3d.Manifold.cylinder(pilot_d + 0.1, pilot_r, pilot_r, 24).translate([px, py, z_split - pilot_d])
                for px, py in pins
            ] + [
                manifold3d.Manifold.cylinder(0.6, pilot_r, pilot_r + 0.25, 24).translate([px, py, z_split - 0.5])
                for px, py in pins
            ]
            top_holes = [
                manifold3d.Manifold.cylinder(odz + 20.0, clr_r, clr_r, 24).translate([px, py, z_split - 0.5])
                for px, py in pins
            ]
            bottom_mf = (bottom_mf + bot_bosses) - manifold3d.Manifold.batch_boolean(bot_holes, manifold3d.OpType.Add) - keepout_mf
            top_mf = (top_mf + top_bosses) - manifold3d.Manifold.batch_boolean(top_holes, manifold3d.OpType.Add) - keepout_mf
            fastener_spec = FastenerSpec(
                kind="m2_insert", locations_mm=pins, hole_diameter_mm=3.2, boss_outer_diameter_mm=5.6, depth_mm=pilot_d
            )
        elif fk == "m3_screw":
            boss_r, pilot_r, pilot_d, clr_r = 3.3, 2.0, 5.5, 1.65
            bot_bosses = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(6.6, boss_r, boss_r, 24).translate([px, py, z_split - 6.6]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            top_bosses = manifold3d.Manifold.batch_boolean(
                [manifold3d.Manifold.cylinder(4.8, boss_r, boss_r, 24).translate([px, py, z_split]) for px, py in pins],
                manifold3d.OpType.Add,
            ) ^ outer_mf
            bot_holes = [
                manifold3d.Manifold.cylinder(pilot_d + 0.1, pilot_r, pilot_r, 24).translate([px, py, z_split - pilot_d])
                for px, py in pins
            ]
            top_holes = [
                manifold3d.Manifold.cylinder(odz + 20.0, clr_r, clr_r, 24).translate([px, py, z_split - 0.5])
                for px, py in pins
            ]
            bottom_mf = (bottom_mf + bot_bosses) - manifold3d.Manifold.batch_boolean(bot_holes, manifold3d.OpType.Add) - keepout_mf
            top_mf = (top_mf + top_bosses) - manifold3d.Manifold.batch_boolean(top_holes, manifold3d.OpType.Add) - keepout_mf
            fastener_spec = FastenerSpec(
                kind="m3_screw", locations_mm=pins, hole_diameter_mm=4.0, boss_outer_diameter_mm=6.6, depth_mm=pilot_d
            )
        elif fk == "snap_fit":
            tab_adds: list[manifold3d.Manifold] = []
            tab_subs: list[manifold3d.Manifold] = []
            for px, py in pins:
                tab = manifold3d.Manifold.cube([2.8, 1.2, 3.2], center=False).translate(
                    [px - 1.4, py - 0.6, z_split - 0.1]
                )
                ridge = manifold3d.Manifold.cube([2.8, 1.65, 0.8], center=False).translate(
                    [px - 1.4, py - 0.6, z_split + 2.2]
                )
                tab_adds.append(tab + ridge)
                tab_subs.append(
                    manifold3d.Manifold.cube([3.4, 2.25, 3.6], center=False).translate(
                        [px - 1.7, py - 0.9, z_split - 0.1]
                    )
                )
            tab_union = manifold3d.Manifold.batch_boolean(tab_adds, manifold3d.OpType.Add) ^ outer_mf
            bottom_mf = (bottom_mf + tab_union) - keepout_mf
            top_mf = (top_mf - manifold3d.Manifold.batch_boolean(tab_subs, manifold3d.OpType.Add)) - keepout_mf
            fastener_spec = FastenerSpec(
                kind="snap_fit", locations_mm=pins, hole_diameter_mm=2.25, boss_outer_diameter_mm=2.8, depth_mm=3.2
            )
        else:
            pin_adds = [
                manifold3d.Manifold.cylinder(1.8, pin_r, pin_r * 0.9, 20).translate(
                    [px, py, z_split - 0.1]
                )
                for px, py in pins
            ]
            pin_subs = [
                manifold3d.Manifold.cylinder(2.2, pin_r + 0.22, pin_r + 0.22, 20).translate(
                    [px, py, z_split - 0.1]
                )
                for px, py in pins
            ]
            bottom_mf = (bottom_mf + manifold3d.Manifold.batch_boolean(pin_adds, manifold3d.OpType.Add)) - keepout_mf
            top_mf = (top_mf - manifold3d.Manifold.batch_boolean(pin_subs, manifold3d.OpType.Add)) - keepout_mf
            fastener_spec = FastenerSpec(
                kind="pin",
                locations_mm=pins,
                hole_diameter_mm=round((pin_r + 0.22) * 2.0, 2),
                boss_outer_diameter_mm=round(pin_r * 2.0, 2),
                depth_mm=1.8,
            )

    warnings = mesh_warnings + list(feat.port_issues)
    if len(pins) < 2:
        warnings.append(f"自定义网格分型面壁厚不足，仅生成 {len(pins)} 根合模定位销（建议 >= 2）")

    bot_mesh = manifold_to_trimesh(bottom_mf)
    top_mesh = manifold_to_trimesh(top_mf)
    top_lifted = top_mesh.copy()
    top_lifted.apply_translation([0.0, 0.0, 8.0])
    asm_mesh = trimesh.util.concatenate([bot_mesh, top_lifted])

    bot_stl = out_dir / "bottom_shell.stl"
    top_stl = out_dir / "top_shell.stl"
    asm_stl = out_dir / "assembly.stl"
    bot_3mf = out_dir / "bottom_shell.3mf"
    top_3mf = out_dir / "top_shell.3mf"

    bot_mesh.export(str(bot_stl))
    top_mesh.export(str(top_stl))
    asm_mesh.export(str(asm_stl))
    bot_mesh.export(str(bot_3mf), file_type="3mf")
    top_mesh.export(str(top_3mf), file_type="3mf")

    return FormShellResult(
        ok=bool(bot_mesh.is_watertight and top_mesh.is_watertight),
        mode="custom_mesh",
        style_or_mesh=Path(mesh_path).name,
        scale_factor=round(scale_factor, 4),
        outer_extents_mm=(round(odx, 2), round(ody, 2), round(odz, 2)),
        parting_z_mm=round(z_split, 3),
        bottom_shell_stl=str(bot_stl),
        top_shell_stl=str(top_stl),
        assembly_stl=str(asm_stl),
        bottom_shell_3mf=str(bot_3mf),
        top_shell_3mf=str(top_3mf),
        outer_master_stl=str(outer_master_stl),
        ports=feat.ports,
        leds=feat.leds if params.led_windows else [],
        semantic_features=feat.semantic_features if params.semantic_cutouts else [],
        fasteners=fastener_spec,
        alignment_pins_mm=pins,
        warnings=warnings,
    )
