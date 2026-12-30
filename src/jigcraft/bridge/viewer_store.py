"""3D 视口网格包注册、LRU 缓存与多板叠层 GLB 索引。"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from jigcraft.cad.interference import _build_component_mesh, _build_dut_pcb_mesh, _build_protrusion_mesh
from jigcraft.cad.pcb_visual import build_pcb_viewer_parts
from jigcraft.ir.models import DutIR

_VIEWER_LOCK = threading.Lock()
_VIEWER_BUNDLES: OrderedDict[str, dict[str, Path]] = OrderedDict()
_VIEWER_MAX_BUNDLES = 32
_OBJ3D_CACHE: OrderedDict[str, tuple[str | None, str | None]] = OrderedDict()
_OBJ3D_MAX_ITEMS = 8

def _export_dut_pcb_preview_stl(dut: DutIR, out_dir: Path) -> Path | None:
    try:
        import trimesh

        pcb_t = float(dut.outline.thickness_mm)
        meshes = [_build_dut_pcb_mesh(dut)]
        for comp in dut.components:
            if comp.bbox_mm is None:
                continue
            try:
                meshes.append(_build_component_mesh(comp.bbox_mm, comp.side, pcb_t, comp.height_mm))
                if comp.through_protrusion_mm > 0.05:
                    meshes.append(
                        _build_protrusion_mesh(comp.bbox_mm, comp.side, pcb_t, comp.through_protrusion_mm)
                    )
            except Exception:
                continue
        combined = trimesh.util.concatenate(meshes) if len(meshes) > 1 else meshes[0]
        dst = out_dir / "dut_pcb_preview.stl"
        combined.export(str(dst))
        return dst if dst.exists() else None
    except Exception:
        return None


def _obj3d_cache_key(snapshot: Any, dut: DutIR) -> str:
    if isinstance(snapshot, dict):
        pcb_uuid = str(snapshot.get("pcbUuid") or snapshot.get("pcb_uuid") or "").strip()
        if pcb_uuid:
            return f"pcb:{pcb_uuid}"
        proj_uuid = str(snapshot.get("projectUuid") or snapshot.get("project_uuid") or "").strip()
        proj_name = str(snapshot.get("projectName") or snapshot.get("project_name") or "").strip()
        if proj_uuid or proj_name:
            return f"proj:{proj_uuid}:{proj_name}"
    if dut.project_uuid:
        return f"proj:{dut.project_uuid}:{dut.project_name}"
    return f"name:{dut.project_name}"


def _resolve_snapshot_obj3d(snapshot: Any, dut: DutIR) -> tuple[str | None, str | None]:
    """提取或复用同板缓存的嘉立创EDA 3D OBJ/ZIP 载荷。"""
    obj_text: str | None = None
    obj_zip_b64: str | None = None
    use_cached = True
    if isinstance(snapshot, dict):
        raw_t = snapshot.get("obj3DText")
        raw_z = snapshot.get("obj3DZipBase64")
        if isinstance(raw_t, str) and raw_t.strip():
            obj_text = raw_t
        if isinstance(raw_z, str) and raw_z.strip():
            obj_zip_b64 = raw_z
        if snapshot.get("useCachedObj3D") is False:
            use_cached = False

    key = _obj3d_cache_key(snapshot, dut)
    with _VIEWER_LOCK:
        if obj_text or obj_zip_b64:
            _OBJ3D_CACHE[key] = (obj_text, obj_zip_b64)
            _OBJ3D_CACHE.move_to_end(key)
            while len(_OBJ3D_CACHE) > _OBJ3D_MAX_ITEMS:
                _OBJ3D_CACHE.popitem(last=False)
            return obj_text, obj_zip_b64
        if use_cached and key in _OBJ3D_CACHE:
            _OBJ3D_CACHE.move_to_end(key)
            return _OBJ3D_CACHE[key]
    return None, None


def _build_pick_targets(
    dut: DutIR,
    *,
    board_id: str | None = None,
    z_offset_mm: float = 0.0,
) -> list[dict[str, Any]]:
    pcb_t = float(dut.outline.thickness_mm)
    targets: list[dict[str, Any]] = []
    for comp in dut.components:
        if comp.bbox_mm is None:
            continue
        bx0, by0, bx1, by1 = comp.bbox_mm
        h = max(0.3, float(comp.height_mm or 1.0))
        if comp.side == "bottom":
            z0 = z_offset_mm - h
            z1 = z_offset_mm
        else:
            z0 = z_offset_mm + pcb_t
            z1 = z_offset_mm + pcb_t + h
        targets.append(
            {
                "designator": comp.designator or "",
                "name": comp.name or "",
                "footprint": comp.footprint or "",
                "side": comp.side,
                "height_mm": round(h, 3),
                "height_source": comp.height_source or "unknown",
                "x_mm": round(float(comp.x_mm), 3),
                "y_mm": round(float(comp.y_mm), 3),
                "bbox_mm": [round(float(bx0), 3), round(float(by0), 3), round(float(bx1), 3), round(float(by1), 3)],
                "z0_mm": round(float(z0), 3),
                "z1_mm": round(float(z1), 3),
                "board_id": board_id,
            }
        )
    return targets


def _register_viewer_bundle(
    dut: DutIR,
    out_dir: Path,
    part_specs: list[tuple[Any, ...]],
    *,
    obj_text: str | None = None,
    obj_zip_b64: str | None = None,
) -> dict[str, Any] | None:
    entries: list[tuple[str, str, str, float, Path, float | None, bool, str, bool]] = []
    for spec in part_specs:
        key, label, color, explode_dir, raw_path = spec[:5]
        opacity = float(spec[5]) if len(spec) >= 6 and spec[5] is not None else None
        highlight = bool(spec[6]) if len(spec) >= 7 else False
        p = Path(raw_path) if raw_path else None
        if p is not None and p.exists() and p.is_file():
            fmt = "glb" if p.suffix.lower() == ".glb" else "stl"
            entries.append((str(key), str(label), str(color), float(explode_dir), p.resolve(), opacity, highlight, fmt, True))

    pcb_parts, has_real_3d = build_pcb_viewer_parts(
        dut,
        out_dir,
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
    )
    if pcb_parts:
        entries.extend(pcb_parts)
    else:
        pcb_stl = _export_dut_pcb_preview_stl(dut, out_dir)
        if pcb_stl is not None and pcb_stl.exists():
            entries.append(("pcb", "PCB 板卡", "#10b981", 0.0, pcb_stl.resolve(), None, False, "stl", True))
    if not entries:
        return None

    token = secrets.token_hex(12)
    path_map = {key: p for key, _, _, _, p, _, _, _, _ in entries}
    with _VIEWER_LOCK:
        _VIEWER_BUNDLES[token] = path_map
        _VIEWER_BUNDLES.move_to_end(token)
        while len(_VIEWER_BUNDLES) > _VIEWER_MAX_BUNDLES:
            _VIEWER_BUNDLES.popitem(last=False)

        return {
            "token": token,
            "has_real_3d": has_real_3d,
            "pick_targets": _build_pick_targets(dut),
            "parts": [
                {
                    "key": key,
                    "label": label,
                    "color": color,
                    "explode_dir": explode_dir,
                    "opacity": opacity,
                    "highlight": highlight,
                    "format": fmt,
                    "default_visible": default_visible,
                    "bytes": int(p.stat().st_size),
                }
                for key, label, color, explode_dir, p, opacity, highlight, fmt, default_visible in entries
            ],
        }


def _register_multiboard_viewer_bundle(res: Any, assembly: Any = None) -> dict[str, Any] | None:
    palette = ["#146c43", "#1d4ed8", "#334155", "#6d28d9", "#9f1239"]
    entries: list[tuple[str, str, str, float, Path, float | None, bool, str, bool]] = []
    b_stl = Path(res.bottom_shell_stl)
    t_stl = Path(res.top_shell_stl)
    if b_stl.exists():
        entries.append(("bottom", "下壳", "#64748b", -1.4, b_stl.resolve(), 0.72, False, "stl", True))
    glb_map: dict[str, str] = getattr(res, "board_glb_paths", None) or {}
    real_flags: dict[str, bool] = getattr(res, "board_real_3d_flags", None) or {}
    for idx, (bid, p_str) in enumerate(res.board_stl_paths.items()):
        glb_str = glb_map.get(bid)
        bp = Path(glb_str) if (glb_str and Path(glb_str).exists()) else Path(p_str)
        if bp.exists():
            col = palette[idx % len(palette)]
            fmt = "glb" if bp.suffix.lower() == ".glb" else "stl"
            suffix = " (真实3D)" if real_flags.get(bid) else ""
            entries.append((f"board_{idx}", f"板层 {idx + 1}: {bid}{suffix}", col, float(idx) * 0.85, bp.resolve(), None, False, fmt, True))
    if t_stl.exists():
        entries.append(("top", "上壳", "#94a3b8", float(len(res.board_stl_paths)) * 0.9 + 0.9, t_stl.resolve(), 0.55, False, "stl", True))
    if not entries:
        return None
    token = secrets.token_hex(12)
    path_map = {key: p for key, _, _, _, p, _, _, _, _ in entries}
    with _VIEWER_LOCK:
        _VIEWER_BUNDLES[token] = path_map
        _VIEWER_BUNDLES.move_to_end(token)
        while len(_VIEWER_BUNDLES) > _VIEWER_MAX_BUNDLES:
            _VIEWER_BUNDLES.popitem(last=False)
    pick_targets: list[dict[str, Any]] = []
    if assembly is not None and getattr(res, "stackup_report", None) is not None:
        from jigcraft.cad.multiboard import transform_dut_ir

        poses = getattr(res.stackup_report, "resolved_poses", None) or {}
        for b in getattr(assembly, "boards", []) or []:
            pose = poses.get(b.board_id)
            if pose is None:
                continue
            try:
                tdut = transform_dut_ir(b.dut, pose)
                pick_targets.extend(
                    _build_pick_targets(tdut, board_id=b.board_id, z_offset_mm=float(pose.z_offset_mm))
                )
            except Exception:
                continue
    return {
        "token": token,
        "has_real_3d": bool(real_flags and any(real_flags.values())),
        "pick_targets": pick_targets,
        "parts": [
            {
                "key": key,
                "label": label,
                "color": color,
                "explode_dir": explode_dir,
                "opacity": opacity,
                "highlight": highlight,
                "format": fmt,
                "default_visible": default_visible,
                "bytes": int(p.stat().st_size),
            }
            for key, label, color, explode_dir, p, opacity, highlight, fmt, default_visible in entries
        ],
    }
_ALLOWED_MESH_EXTS = {".glb", ".gltf", ".stl", ".obj", ".3mf"}
_ALLOWED_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
_ARTIFACT_EXTS = {".stl", ".step", ".stp", ".epcb2", ".svg", ".png", ".json", ".py", ".html", ".3mf", ".csv", ".md", ".zip"}

