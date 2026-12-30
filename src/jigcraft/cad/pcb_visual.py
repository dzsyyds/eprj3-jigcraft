"""彩色 PCB 与真实 3D 器件模型 (OBJ+MTL → GLB) 渲染导出引擎。

单一真源 (SSOT)：
1. 真实 3D 模式：从嘉立创EDA `get3DFile` 导出的 Wavefront `.obj` + `.mtl` (含 `.zip`)
   安全解包、自动校正 Y-up/Z-up 与单位比例、对齐到 DutIR 板框与层高，
   导出保留真实材质配色的轻量二进制 `.glb` (`pcb_real.glb`)，并同步导出
   半透明语义安全包络 (`pcb_envelope.glb`) 供用户在 3D 视口一键切换。
2. 分色兜底模式：离线快照、演示板或无 3D 模型板卡时，导出按器件语义分色的
   多材质 `.glb` (`pcb_colored.glb`)：阻焊绿板/多层配色、沉金焊盘、深灰 IC、
   拉丝银连接器、排针、暖黄 LED、电解电容、陶瓷电容、深石板电阻与黄铜通孔焊脚。
"""

from __future__ import annotations

import base64
import io
import math
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from shapely.geometry import Point

from jigcraft.cad.interference import (
    _build_component_mesh,
    _build_dut_pcb_mesh,
    _build_protrusion_mesh,
    board_shapely_polygon,
)
from jigcraft.eda.extractor import classify_component_semantic_role
from jigcraft.ir.models import ComponentRecord, DutIR

_MAX_ZIP_BYTES = 20 * 1024 * 1024
_MAX_ZIP_TOTAL_UNCOMPRESSED = 80 * 1024 * 1024
_MAX_TEXTURE_BYTES = 4 * 1024 * 1024
_ALLOWED_MODEL_EXTS = frozenset({".obj", ".mtl"})
_ALLOWED_TEXTURE_EXTS = frozenset({".png", ".jpg", ".jpeg"})

_BOARD_GROUP_RE = re.compile(r"^(?:board|pcb|substrate|outline)(?:$|[_\-\s])", re.I)

# 多板叠层默认阻焊色（每层有明显区分度且保持真实 PCB 质感）
MULTIBOARD_SOLDER_MASK_RGB: list[tuple[int, int, int]] = [
    (20, 108, 67),   # 经典绿油
    (29, 78, 216),   # 宝蓝
    (30, 41, 59),    # 哑光黑
    (109, 40, 217),  # 紫油
    (159, 18, 57),   # 酒红
]

# 语义材质调色板: (r, g, b, a, metallic, roughness)
_SEMANTIC_MATERIALS: dict[str, tuple[int, int, int, int, float, float]] = {
    "pcb_board": (20, 108, 67, 255, 0.08, 0.55),
    "pcb_pads": (218, 175, 55, 255, 0.78, 0.26),
    "ic": (32, 37, 46, 255, 0.06, 0.52),
    "connector": (203, 213, 225, 255, 0.78, 0.25),
    "header": (30, 41, 59, 255, 0.08, 0.55),
    "header_pins": (234, 179, 8, 255, 0.80, 0.25),
    "shield": (148, 163, 184, 255, 0.72, 0.30),
    "led": (253, 224, 71, 255, 0.05, 0.22),
    "electrolytic": (147, 197, 253, 255, 0.62, 0.30),
    "passive_r": (51, 65, 85, 255, 0.10, 0.50),
    "passive_c": (180, 110, 45, 255, 0.12, 0.42),
    "generic": (78, 92, 110, 255, 0.15, 0.48),
    "tht_pins": (217, 155, 40, 255, 0.75, 0.30),
}

_IC_RE = re.compile(r"\b(?:IC|QFN|QFP|TQFP|LQFP|SOP|SOIC|SSOP|TSSOP|MSOP|BGA|DIP|SOT[-_]?23[-_]?[56])\b", re.I)
_ELEC_RE = re.compile(r"CAP[-_]?AE|ELEC|ELECTROLYTIC|CP[-_]?ELEC", re.I)
_RES_RE = re.compile(r"(?:^|[_\-\s])RES(?:$|[_\-\s\d])|\bR0\d{3}\b|\bR1\d{3}\b", re.I)
_CAP_RE = re.compile(r"(?:^|[_\-\s])CAP(?:$|[_\-\s\d])|\bC0\d{3}\b|\bC1\d{3}\b", re.I)


def _make_pbr_material(
    name: str,
    rgba: tuple[int, int, int, int],
    *,
    metallic: float = 0.12,
    roughness: float = 0.48,
    alpha_mode: str | None = None,
) -> trimesh.visual.material.PBRMaterial:
    r, g, b, a = [max(0, min(255, int(v))) for v in rgba]
    mode = alpha_mode if alpha_mode else ("BLEND" if a < 250 else "OPAQUE")
    return trimesh.visual.material.PBRMaterial(
        name=name,
        baseColorFactor=[r / 255.0, g / 255.0, b / 255.0, a / 255.0],
        metallicFactor=float(max(0.0, min(1.0, metallic))),
        roughnessFactor=float(max(0.04, min(1.0, roughness))),
        doubleSided=True,
        alphaMode=mode,
    )


def _semantic_pbr(
    category: str,
    *,
    board_color_rgb: tuple[int, int, int] = (20, 108, 67),
    opacity: float = 1.0,
) -> trimesh.visual.material.PBRMaterial:
    r, g, b, a, met, rgh = _SEMANTIC_MATERIALS.get(category, _SEMANTIC_MATERIALS["generic"])
    if category == "pcb_board":
        r, g, b = board_color_rgb
    alpha = max(12, min(255, int(round(a * max(0.05, min(1.0, opacity))))))
    return _make_pbr_material(
        f"jigcraft_{category}",
        (r, g, b, alpha),
        metallic=met,
        roughness=rgh,
        alpha_mode="BLEND" if alpha < 250 else "OPAQUE",
    )


def _attach_material(mesh: trimesh.Trimesh, mat: trimesh.visual.material.PBRMaterial) -> trimesh.Trimesh:
    mesh.visual = trimesh.visual.TextureVisuals(material=mat)
    return mesh


def _classify_visual_category(comp: ComponentRecord) -> str:
    des = (comp.designator or "").strip().upper()
    fp = comp.footprint or ""
    name = comp.name or ""
    probe = f"{fp} {name}".strip()
    role = comp.semantic_role or classify_component_semantic_role(fp, name, des)

    if role == "connector":
        return "connector"
    if role == "header":
        return "header"
    if role == "shield":
        return "shield"
    if role == "led":
        return "led"
    if _ELEC_RE.search(probe) or (des.startswith("C") and float(comp.height_mm) >= 4.0):
        return "electrolytic"
    if role == "power" or des.startswith("U") or _IC_RE.search(probe):
        return "ic"
    if des.startswith("R") or _RES_RE.search(probe):
        return "passive_r"
    if des.startswith("C") or _CAP_RE.search(probe):
        return "passive_c"
    return "generic"


def _classify_group_name_category(group_name: str, dut: DutIR) -> str:
    if _BOARD_GROUP_RE.search(group_name):
        return "pcb_board"
    for comp in dut.components:
        des = (comp.designator or "").strip()
        if not des:
            continue
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(des)}(?![A-Za-z0-9])", group_name, re.I):
            return _classify_visual_category(comp)
    low = group_name.lower()
    if any(k in low for k in ("usb", "type-c", "typec", "conn", "jack", "jst", "hdmi", "rj45")):
        return "connector"
    if any(k in low for k in ("hdr", "header", "pin")):
        return "header"
    if any(k in low for k in ("shield", "wroom", "rf")):
        return "shield"
    if "led" in low:
        return "led"
    if any(k in low for k in ("elec", "cap-ae", "ae_")):
        return "electrolytic"
    if any(k in low for k in ("qfn", "qfp", "sop", "soic", "bga", "mcu", "ic", "stm32", "esp32")):
        return "ic"
    if re.search(r"(?:^|[_\-])r\d+", low):
        return "passive_r"
    if re.search(r"(?:^|[_\-])c\d+", low):
        return "passive_c"
    return "generic"


def _board_center_xy(dut: DutIR) -> tuple[float, float]:
    bx0, by0, bx1, by1 = dut.outline.bbox_mm
    return (0.5 * (bx0 + bx1), 0.5 * (by0 + by1))


def _apply_board_pose_matrix(dut: DutIR, pose: Any | None) -> np.ndarray:
    """构建与 multiboard.transform_dut_ir + build_transformed_board_meshes 完全一致的 4×4 矩阵。"""
    mat = np.eye(4, dtype=float)
    if pose is None:
        return mat
    cx, cy = _board_center_xy(dut)
    pcb_t = float(dut.outline.thickness_mm)

    # 1) 平移到板心
    t_to_origin = np.eye(4, dtype=float)
    t_to_origin[0, 3] = -cx
    t_to_origin[1, 3] = -cy

    # 2) 若 flip_180：绕 X 轴翻转 180° 并保持板厚在 [0, pcb_t]
    flip_mat = np.eye(4, dtype=float)
    if bool(getattr(pose, "flip_180", False)):
        flip_mat[1, 1] = -1.0
        flip_mat[2, 2] = -1.0
        flip_mat[2, 3] = pcb_t

    # 3) 绕 Z 轴旋转 rot_z_deg
    rad = math.radians(float(getattr(pose, "rot_z_deg", 0.0)))
    ca, sa = math.cos(rad), math.sin(rad)
    rot_z = np.eye(4, dtype=float)
    rot_z[0, 0] = ca
    rot_z[0, 1] = -sa
    rot_z[1, 0] = sa
    rot_z[1, 1] = ca

    # 4) 平移回 (cx + dx, cy + dy, z_offset)
    t_back = np.eye(4, dtype=float)
    t_back[0, 3] = cx + float(getattr(pose, "dx_mm", 0.0))
    t_back[1, 3] = cy + float(getattr(pose, "dy_mm", 0.0))
    t_back[2, 3] = float(getattr(pose, "z_offset_mm", 0.0))

    return t_back @ rot_z @ flip_mat @ t_to_origin


def _build_pad_meshes(dut: DutIR, pcb_t: float, max_pads: int = 400) -> list[trimesh.Trimesh]:
    meshes: list[trimesh.Trimesh] = []
    # 安装孔沉金环
    for mh in dut.mounting_holes:
        r_in = max(0.3, float(mh.diameter_mm) * 0.5)
        r_out = r_in + 0.75
        try:
            ring_poly = Point(mh.x_mm, mh.y_mm).buffer(r_out).difference(Point(mh.x_mm, mh.y_mm).buffer(r_in))
            for z0 in (pcb_t, -0.05):
                rm = trimesh.creation.extrude_polygon(ring_poly, height=0.05)
                rm.apply_translation([0.0, 0.0, z0])
                meshes.append(rm)
        except Exception:
            continue

    # 焊盘表面薄层（最多 400 个，优先大尺寸/过孔/底部测试点）
    pads_sorted = sorted(
        dut.pads,
        key=lambda p: (
            0 if p.is_exposed_bottom else 1,
            -(float(p.width_mm) * float(p.height_mm)),
        ),
    )[:max_pads]
    for pad in pads_sorted:
        pw = max(0.22, min(12.0, float(pad.width_mm)))
        ph = max(0.22, min(12.0, float(pad.height_mm)))
        sides: list[str]
        if pad.side == "both" or pad.hole_diameter_mm > 0.15:
            sides = ["top", "bottom"]
        elif pad.side == "bottom":
            sides = ["bottom"]
        else:
            sides = ["top"]
        for s in sides:
            cz = (pcb_t + 0.03) if s == "top" else -0.03
            if str(pad.shape).upper() in ("ELLIPSE", "CIRCLE", "ROUND"):
                rx = pw * 0.5
                try:
                    pm = trimesh.creation.cylinder(radius=rx, height=0.06, sections=16)
                    if abs(pw - ph) > 0.05:
                        pm.apply_scale([1.0, ph / pw, 1.0])
                except Exception:
                    continue
            else:
                pm = trimesh.creation.box(extents=[pw, ph, 0.06])
            if abs(float(pad.rotation_deg)) > 0.1:
                rot = trimesh.transformations.rotation_matrix(math.radians(float(pad.rotation_deg)), [0.0, 0.0, 1.0])
                pm.apply_transform(rot)
            pm.apply_translation([float(pad.x_mm), float(pad.y_mm), cz])
            meshes.append(pm)
    return meshes


def _concat_safe(meshes: list[trimesh.Trimesh]) -> trimesh.Trimesh | None:
    valid = [m for m in meshes if m is not None and not m.is_empty and len(m.faces) > 0]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    return trimesh.util.concatenate(valid)


def build_colored_pcb_glb(
    dut: DutIR,
    out_path: Path,
    *,
    pose: Any | None = None,
    board_color_rgb: tuple[int, int, int] = (20, 108, 67),
    include_board: bool = True,
    include_pads: bool = True,
    opacity: float = 1.0,
) -> Path | None:
    """导出按语义分色的多材质 PCB + 器件包络 GLB（兼容无 3D 模型与安全包络叠加层）。"""
    try:
        pcb_t = float(dut.outline.thickness_mm)
        buckets: dict[str, list[trimesh.Trimesh]] = {}

        if include_board:
            try:
                buckets.setdefault("pcb_board", []).append(_build_dut_pcb_mesh(dut))
            except Exception:
                pass
        if include_pads:
            pad_meshes = _build_pad_meshes(dut, pcb_t)
            if pad_meshes:
                buckets.setdefault("pcb_pads", []).extend(pad_meshes)

        for comp in dut.components:
            if comp.bbox_mm is None:
                continue
            cat = _classify_visual_category(comp)
            try:
                if comp.height_mm > 0.05:
                    cm = _build_component_mesh(comp.bbox_mm, comp.side, pcb_t, float(comp.height_mm))
                    buckets.setdefault(cat, []).append(cm)
                    # 排针顶部增加一段镀金针尖视觉辨识
                    if cat == "header" and float(comp.height_mm) >= 3.0 and include_board:
                        bx0, by0, bx1, by1 = comp.bbox_mm
                        cx = 0.5 * (bx0 + bx1)
                        cy = 0.5 * (by0 + by1)
                        pw = max(0.3, (bx1 - bx0) * 0.55)
                        ph = max(0.3, (by1 - by0) * 0.55)
                        pin_h = min(2.2, max(0.8, float(comp.height_mm) * 0.35))
                        tip_z = (pcb_t + float(comp.height_mm) - pin_h * 0.5) if comp.side == "top" else (-float(comp.height_mm) + pin_h * 0.5)
                        tip = trimesh.creation.box(extents=[pw, ph, pin_h])
                        tip.apply_translation([cx, cy, tip_z])
                        buckets.setdefault("header_pins", []).append(tip)
                if comp.through_protrusion_mm > 0.05:
                    pm = _build_protrusion_mesh(comp.bbox_mm, comp.side, pcb_t, float(comp.through_protrusion_mm))
                    buckets.setdefault("tht_pins", []).append(pm)
            except Exception:
                continue

        scene = trimesh.Scene()
        pose_mat = _apply_board_pose_matrix(dut, pose)
        has_pose = pose is not None

        for cat, mlist in buckets.items():
            merged = _concat_safe(mlist)
            if merged is None:
                continue
            if has_pose:
                merged.apply_transform(pose_mat)
            mat = _semantic_pbr(cat, board_color_rgb=board_color_rgb, opacity=opacity)
            _attach_material(merged, mat)
            scene.add_geometry(merged, node_name=f"layer_{cat}", geom_name=f"geom_{cat}")

        if not scene.geometry:
            return None
        out_path.parent.mkdir(parents=True, exist_ok=True)
        glb_bytes = scene.export(file_type="glb")
        if not glb_bytes or len(glb_bytes) < 64:
            return None
        out_path.write_bytes(glb_bytes)
        return out_path if out_path.exists() else None
    except Exception:
        return None


def _is_safe_rel_path(name: str) -> bool:
    norm = name.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or ":" in norm:
        return False
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return False
    return True


def _extract_obj_bundle_to_dir(
    tmp_dir: Path,
    *,
    obj_text: str | None = None,
    obj_zip_b64: str | None = None,
) -> Path | None:
    """安全解包 OBJ+MTL(+贴图) 到临时目录，返回主 `.obj` 路径。"""
    if isinstance(obj_zip_b64, str) and obj_zip_b64.strip():
        try:
            raw_bytes = base64.b64decode(obj_zip_b64.strip())
        except Exception:
            return None
        if len(raw_bytes) > _MAX_ZIP_BYTES:
            return None
        if raw_bytes.startswith(b"PK"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                    total_uncompressed = 0
                    obj_candidates: list[tuple[int, Path]] = []
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        # 拒绝 symlink (Unix external_attr 0o120000)
                        if (info.external_attr >> 16) & 0o170000 == 0o120000:
                            return None
                        if not _is_safe_rel_path(info.filename):
                            continue
                        ext = Path(info.filename).suffix.lower()
                        if ext not in _ALLOWED_MODEL_EXTS and ext not in _ALLOWED_TEXTURE_EXTS:
                            continue
                        if ext in _ALLOWED_TEXTURE_EXTS and info.file_size > _MAX_TEXTURE_BYTES:
                            continue
                        total_uncompressed += max(0, int(info.file_size))
                        if total_uncompressed > _MAX_ZIP_TOTAL_UNCOMPRESSED:
                            return None
                        rel = Path(*[p for p in info.filename.replace("\\", "/").split("/") if p])
                        dst = (tmp_dir / rel).resolve()
                        if not str(dst).startswith(str(tmp_dir.resolve())):
                            continue
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        data = zf.read(info)
                        dst.write_bytes(data)
                        if ext == ".obj":
                            obj_candidates.append((len(data), dst))
                    if obj_candidates:
                        obj_candidates.sort(key=lambda item: item[0], reverse=True)
                        return obj_candidates[0][1]
                    return None
            except Exception:
                return None
        # 非 PK 魔数时按纯 OBJ 文本兼容
        try:
            text = raw_bytes.decode("utf-8", errors="replace")
            if text.strip():
                obj_file = tmp_dir / "model.obj"
                obj_file.write_text(text, encoding="utf-8")
                return obj_file
        except Exception:
            return None

    if isinstance(obj_text, str) and obj_text.strip():
        obj_file = tmp_dir / "model.obj"
        obj_file.write_text(obj_text, encoding="utf-8")
        return obj_file

    return None


def _color_to_rgba255(raw: Any, fallback: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if raw is None:
        return fallback
    arr = np.asarray(raw, dtype=float).flatten()
    if arr.size < 3:
        return fallback
    vals = arr[:4] if arr.size >= 4 else np.append(arr[:3], 1.0)
    if float(np.max(vals)) <= 1.05:
        vals = vals * 255.0
    return (
        int(max(0, min(255, round(float(vals[0]))))),
        int(max(0, min(255, round(float(vals[1]))))),
        int(max(0, min(255, round(float(vals[2]))))),
        int(max(0, min(255, round(float(vals[3]))))),
    )


def _has_meaningful_material(mesh: trimesh.Trimesh) -> bool:
    vis = getattr(mesh, "visual", None)
    if vis is None:
        return False
    mat = getattr(vis, "material", None)
    if mat is not None:
        if isinstance(mat, trimesh.visual.material.PBRMaterial):
            return mat.baseColorFactor is not None or mat.baseColorTexture is not None
        if isinstance(mat, trimesh.visual.material.SimpleMaterial):
            return mat.diffuse is not None or getattr(mat, "image", None) is not None
    kind = getattr(vis, "kind", None)
    if kind in ("face", "vertex"):
        return True
    return False


def _normalize_mesh_material(
    mesh: trimesh.Trimesh,
    geom_name: str,
    dut: DutIR,
    *,
    board_color_rgb: tuple[int, int, int],
) -> None:
    vis = getattr(mesh, "visual", None)
    mat = getattr(vis, "material", None) if vis is not None else None

    if isinstance(mat, trimesh.visual.material.PBRMaterial):
        mat.doubleSided = True
        if mat.metallicFactor is None:
            mat.metallicFactor = 0.15
        if mat.roughnessFactor is None:
            mat.roughnessFactor = 0.45
        return

    if isinstance(mat, trimesh.visual.material.SimpleMaterial):
        img = getattr(mat, "image", None)
        if img is not None:
            pbr = trimesh.visual.material.PBRMaterial(
                name=str(getattr(mat, "name", geom_name) or geom_name),
                baseColorTexture=img,
                metallicFactor=0.10,
                roughnessFactor=0.52,
                doubleSided=True,
            )
            uv = getattr(vis, "uv", None)
            mesh.visual = trimesh.visual.TextureVisuals(uv=uv, material=pbr)
            return
        rgba = _color_to_rgba255(getattr(mat, "diffuse", None), (160, 170, 184, 255))
        spec = getattr(mat, "specular", None)
        spec_luma = 0.0
        if spec is not None:
            s_arr = np.asarray(spec, dtype=float).flatten()
            if s_arr.size >= 3:
                spec_luma = float(np.mean(s_arr[:3]))
                if spec_luma > 1.05:
                    spec_luma /= 255.0
        gloss = float(getattr(mat, "glossiness", 32.0) or 32.0)
        # 根据高光强度推导更自然的 PBR 金属度/粗糙度，避免黑色塑壳死黑
        rgh = max(0.18, min(0.82, 1.0 - min(0.75, gloss / 128.0)))
        met = 0.72 if spec_luma >= 0.58 else (0.28 if spec_luma >= 0.35 else 0.08)
        # 避免纯白/纯灰 MTL 丢色过平
        pbr = _make_pbr_material(
            str(getattr(mat, "name", geom_name) or geom_name),
            rgba,
            metallic=met,
            roughness=rgh,
        )
        _attach_material(mesh, pbr)
        return

    if getattr(vis, "kind", None) in ("face", "vertex"):
        return

    # 无 MTL 材质时按器件名/位号语义配色，避免单色白模或纯绿
    cat = _classify_group_name_category(geom_name, dut)
    _attach_material(mesh, _semantic_pbr(cat, board_color_rgb=board_color_rgb))


def build_real_pcb_glb_from_obj_payload(
    dut: DutIR,
    out_path: Path,
    *,
    obj_text: str | None = None,
    obj_zip_b64: str | None = None,
    pose: Any | None = None,
    board_color_rgb: tuple[int, int, int] = (20, 108, 67),
) -> Path | None:
    """将嘉立创EDA导出的真实 3D OBJ+MTL 对齐到 DutIR 并导出为二进制 `.glb`。"""
    if not (isinstance(obj_text, str) and obj_text.strip()) and not (
        isinstance(obj_zip_b64, str) and obj_zip_b64.strip()
    ):
        return None

    try:
        with tempfile.TemporaryDirectory(prefix="jigcraft_obj3d_") as td:
            tmp_dir = Path(td)
            obj_file = _extract_obj_bundle_to_dir(
                tmp_dir, obj_text=obj_text, obj_zip_b64=obj_zip_b64
            )
            if obj_file is None or not obj_file.exists():
                return None

            loaded = trimesh.load(str(obj_file), force="scene", process=False)
            if not isinstance(loaded, trimesh.Scene) or not loaded.geometry:
                return None

            parts: list[tuple[str, trimesh.Trimesh]] = []
            for node_name in list(loaded.graph.nodes_geometry):
                try:
                    tf_mat, geom_name = loaded.graph[node_name]
                    src_geom = loaded.geometry.get(geom_name)
                    if not isinstance(src_geom, trimesh.Trimesh) or src_geom.is_empty or len(src_geom.faces) == 0:
                        continue
                    m = src_geom.copy()
                    if tf_mat is not None:
                        m.apply_transform(tf_mat)
                    label = str(node_name or geom_name or f"part_{len(parts)}")
                    parts.append((label, m))
                except Exception:
                    continue

            if not parts:
                return None

            # 1) 识别整体跨度、Y-up vs Z-up 与单位比例
            all_bounds = np.array([m.bounds for _, m in parts], dtype=float)
            gmin = all_bounds[:, 0, :].min(axis=0)
            gmax = all_bounds[:, 1, :].max(axis=0)
            span_x = float(gmax[0] - gmin[0])
            span_y = float(gmax[1] - gmin[1])
            span_z = float(gmax[2] - gmin[2])

            up_axis = "z"
            if span_y < min(span_x, span_z) * 0.45 and max(span_x, span_z) > 0.0:
                up_axis = "y"

            rot_y_to_z = np.eye(4, dtype=float)
            if up_axis == "y":
                # (x, y, z) -> (x, -z, y)，即绕 X 轴旋转 +90°
                rot_y_to_z = np.array(
                    [
                        [1.0, 0.0, 0.0, 0.0],
                        [0.0, 0.0, -1.0, 0.0],
                        [0.0, 1.0, 0.0, 0.0],
                        [0.0, 0.0, 0.0, 1.0],
                    ],
                    dtype=float,
                )
                for _, m in parts:
                    m.apply_transform(rot_y_to_z)
                all_bounds = np.array([m.bounds for _, m in parts], dtype=float)
                gmin = all_bounds[:, 0, :].min(axis=0)
                gmax = all_bounds[:, 1, :].max(axis=0)
                span_x = float(gmax[0] - gmin[0])
                span_y = float(gmax[1] - gmin[1])

            dut_w = max(1.0, float(dut.outline.width_mm))
            dut_h = max(1.0, float(dut.outline.height_mm))
            dut_max = max(dut_w, dut_h)
            horiz_max = max(span_x, span_y)
            ratio = horiz_max / dut_max if dut_max > 0 else 1.0

            has_board_geom = any(_BOARD_GROUP_RE.search(nm) for nm, _ in parts)
            if 25.0 <= ratio <= 55.0:
                scale = 0.0254  # mil -> mm
            elif 0.0005 <= ratio <= 0.005 and horiz_max < 1.0:
                scale = 1000.0  # m -> mm
            elif has_board_geom and 0.05 <= ratio <= 0.2:
                scale = 10.0  # cm -> mm
            else:
                scale = 1.0

            if abs(scale - 1.0) > 1e-6:
                for _, m in parts:
                    m.apply_scale(scale)

            # 2) 寻找板体基板网格（按命名或扁平尺寸匹配）
            board_idx: int | None = None
            for i, (nm, m) in enumerate(parts):
                b0, b1 = m.bounds
                dx, dy, dz = float(b1[0] - b0[0]), float(b1[1] - b0[1]), float(b1[2] - b0[2])
                if _BOARD_GROUP_RE.search(nm) and 0.2 <= dz <= 6.0:
                    board_idx = i
                    break
                if board_idx is None and 0.3 <= dz <= 5.0:
                    if 0.8 * dut_w <= dx <= 1.2 * dut_w and 0.8 * dut_h <= dy <= 1.2 * dut_h:
                        board_idx = i

            ox0, oy0, ox1, oy1 = dut.outline.bbox_mm
            dut_cx = 0.5 * (ox0 + ox1)
            dut_cy = 0.5 * (oy0 + oy1)
            pcb_t = float(dut.outline.thickness_mm)

            shift_x = 0.0
            shift_y = 0.0
            shift_z = 0.0
            has_real_board = board_idx is not None

            if board_idx is not None:
                b0, b1 = parts[board_idx][1].bounds
                bcx = 0.5 * float(b0[0] + b1[0])
                bcy = 0.5 * float(b0[1] + b1[1])
                if math.hypot(bcx - dut_cx, bcy - dut_cy) > 0.5:
                    shift_x = dut_cx - bcx
                    shift_y = dut_cy - bcy
                shift_z = -float(b0[2])
            else:
                all_bounds = np.array([m.bounds for _, m in parts], dtype=float)
                gmin = all_bounds[:, 0, :].min(axis=0)
                gmax = all_bounds[:, 1, :].max(axis=0)
                gcx = 0.5 * float(gmin[0] + gmax[0])
                gcy = 0.5 * float(gmin[1] + gmax[1])
                # 若模型包围盒明显偏离 DutIR 板框，按器件质心对齐
                outside = (
                    gmax[0] < ox0 - 3.0
                    or gmin[0] > ox1 + 3.0
                    or gmax[1] < oy0 - 3.0
                    or gmin[1] > oy1 + 3.0
                )
                if outside or math.hypot(gcx - dut_cx, gcy - dut_cy) > max(dut_w, dut_h) * 0.45:
                    if dut.components:
                        target_cx = float(np.mean([c.x_mm for c in dut.components]))
                        target_cy = float(np.mean([c.y_mm for c in dut.components]))
                    else:
                        target_cx, target_cy = dut_cx, dut_cy
                    shift_x = target_cx - gcx
                    shift_y = target_cy - gcy
                # 无基板时将器件底部（第 25 百分位）贴齐 PCB 顶面 z = thickness_mm
                bottom_zs = np.array([float(b[0][2]) for b in all_bounds], dtype=float)
                base_z = float(np.percentile(bottom_zs, 25))
                shift_z = pcb_t - base_z

            shift_vec = [shift_x, shift_y, shift_z]
            pose_mat = _apply_board_pose_matrix(dut, pose)
            has_pose = pose is not None

            scene = trimesh.Scene()
            # 无基板几何时自动补上真实绿油 PCB 基板 + 沉金焊盘
            if not has_real_board:
                try:
                    sub_mesh = _build_dut_pcb_mesh(dut)
                    if has_pose:
                        sub_mesh.apply_transform(pose_mat)
                    _attach_material(sub_mesh, _semantic_pbr("pcb_board", board_color_rgb=board_color_rgb))
                    scene.add_geometry(sub_mesh, node_name="dut_substrate", geom_name="geom_dut_substrate")
                except Exception:
                    pass
                pad_merged = _concat_safe(_build_pad_meshes(dut, pcb_t))
                if pad_merged is not None:
                    if has_pose:
                        pad_merged.apply_transform(pose_mat)
                    _attach_material(pad_merged, _semantic_pbr("pcb_pads"))
                    scene.add_geometry(pad_merged, node_name="dut_pads", geom_name="geom_dut_pads")

            for i, (nm, m) in enumerate(parts):
                m.apply_translation(shift_vec)
                if has_pose:
                    m.apply_transform(pose_mat)
                _normalize_mesh_material(m, nm, dut, board_color_rgb=board_color_rgb)
                safe_name = re.sub(r"[^\w\-]+", "_", nm).strip("_") or f"part_{i}"
                scene.add_geometry(m, node_name=f"{safe_name}_{i}", geom_name=f"g_{safe_name}_{i}")

            if not scene.geometry:
                return None
            out_path.parent.mkdir(parents=True, exist_ok=True)
            glb_bytes = scene.export(file_type="glb")
            if not glb_bytes or len(glb_bytes) < 64:
                return None
            out_path.write_bytes(glb_bytes)
            return out_path if out_path.exists() else None
    except Exception:
        return None


def build_pcb_viewer_parts(
    dut: DutIR,
    out_dir: Path,
    *,
    obj_text: str | None = None,
    obj_zip_b64: str | None = None,
    board_color_rgb: tuple[int, int, int] = (20, 108, 67),
) -> tuple[list[tuple[str, str, str, float, Path, float | None, bool, str, bool]], bool]:
    """构建单板 PCB 3D 视口部件列表。

    返回 `(entries, has_real_3d)`，其中每项为:
    `(key, label, color, explode_dir, path, opacity, highlight, fmt, default_visible)`
    """
    entries: list[tuple[str, str, str, float, Path, float | None, bool, str, bool]] = []
    real_glb = build_real_pcb_glb_from_obj_payload(
        dut,
        out_dir / "pcb_real.glb",
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
        board_color_rgb=board_color_rgb,
    )
    if real_glb is not None and real_glb.exists():
        entries.append(("pcb", "PCB 真实 3D", "#10b981", 0.0, real_glb.resolve(), None, False, "glb", True))
        env_glb = build_colored_pcb_glb(
            dut,
            out_dir / "pcb_envelope.glb",
            include_board=False,
            include_pads=False,
            opacity=0.45,
        )
        if env_glb is not None and env_glb.exists():
            entries.append(("pcb_env", "安全包络", "#38bdf8", 0.0, env_glb.resolve(), 0.42, False, "glb", False))
        return entries, True

    colored_glb = build_colored_pcb_glb(
        dut,
        out_dir / "pcb_colored.glb",
        board_color_rgb=board_color_rgb,
    )
    if colored_glb is not None and colored_glb.exists():
        entries.append(("pcb", "PCB 分色模型", "#10b981", 0.0, colored_glb.resolve(), None, False, "glb", True))
        return entries, False

    return entries, False
