"""面向 嘉立创EDA专业版 `.eext` 伴侣插件的本地 HTTP 环回桥接服务 (`127.0.0.1`)。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import ValidationError

from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure
from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.code_sandbox import run_self_healing_codegen
from jigcraft.cad.custom_recipe import CustomShellRecipe, parse_prompt_to_recipe
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.interference import _build_component_mesh, _build_dut_pcb_mesh, _build_protrusion_mesh, check_interference
from jigcraft.cad.pcb_visual import build_pcb_viewer_parts
from jigcraft.cad.multiboard import (
    MultiBoardShellParams,
    build_demo_multiboard_payload,
    check_stackup_clearance,
    generate_multiboard_enclosure,
)
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.carrier_pcb import export_carrier_fab_pack, prepare_carrier_pcb_args
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.dxf_sync import prepare_dxf_clone_args, sync_dxf_to_lceda
from jigcraft.eda.extractor import apply_component_overrides, extract_from_snapshot_json
from jigcraft.eda.height_catalog import (
    apply_height_catalog,
    delete_catalog_entry,
    get_height_catalog_path,
    load_height_catalog,
    upsert_catalog_entries,
)
from jigcraft.eda.lceda_client import LcedaClient, LcedaCliError
from jigcraft.eda.native_shell import export_native_shell_epcb2
from jigcraft.ir.models import (
    AssemblyIR,
    BoardLayerSpec,
    BoardMateRule,
    BoardOutline,
    BoardPose,
    ComponentOverride,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
)
from jigcraft.job_manager import JobManager
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.panel_dft import build_panel_dft_bundle
from jigcraft.solver.svg_overlay import render_overlay_svg

BRIDGE_VERSION = "0.9.5"
API_VERSION = 2
MIN_EXTENSION_VERSION = "0.7.1"
_ENDPOINTS = [
    "/health",
    "/ui",
    "/ui/meta",
    "/ui/viewer3d.js",
    "/api/demo-board",
    "/api/open-dir",
    "/api/viewer-mesh",
    "/api/inspect",
    "/api/audit",
    "/api/component-overrides",
    "/api/height-catalog",
    "/api/plan-jig",
    "/api/plan-carrier-pcb",
    "/api/export-carrier-fab",
    "/api/panel-dft",
    "/api/parse-recipe",
    "/api/gen-form",
    "/api/gen-shell",
    "/api/ai-shell",
    "/api/ai-codegen",
    "/api/sync-dxf",
    "/api/multiboard/demo",
    "/api/multiboard/check",
    "/api/multiboard/generate",
    "/api/jobs",
    "/api/jobs/{id}",
    "/api/jobs/{id}/events",
    "/api/jobs/{id}/cancel",
    "/api/jobs/{id}/thumb",
]


def _parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    m = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)", str(raw))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _ext_version_upgrade_error(raw_ver: str | None) -> dict[str, Any] | None:
    """若请求显式携带过旧的 X-JigCraft-Ext-Version，返回 426 升级提示载荷；未携带则放行。"""
    if not raw_ver or not raw_ver.strip():
        return None
    parsed = _parse_semver(raw_ver)
    min_parsed = _parse_semver(MIN_EXTENSION_VERSION)
    if parsed is None or min_parsed is None:
        return None
    if parsed < min_parsed:
        return {
            "ok": False,
            "code": "UPGRADE_REQUIRED",
            "current_version": raw_ver.strip(),
            "min_extension_version": MIN_EXTENSION_VERSION,
            "bridge_version": BRIDGE_VERSION,
            "api_version": API_VERSION,
            "message": f"当前扩展版本 ({raw_ver.strip()}) 过旧，请升级至 v{BRIDGE_VERSION}（最低要求 v{MIN_EXTENSION_VERSION}）",
        }
    return None

_VIEWER_LOCK = threading.Lock()
_VIEWER_BUNDLES: OrderedDict[str, dict[str, Path]] = OrderedDict()
_VIEWER_MAX_BUNDLES = 32
_OBJ3D_CACHE: OrderedDict[str, tuple[str | None, str | None]] = OrderedDict()
_OBJ3D_MAX_ITEMS = 6
_MAX_DXF_BYTES = 10 * 1024 * 1024
_MAX_BODY_BYTES = 48 * 1024 * 1024
_MAX_CHUNK_HEADER_LINE = 4096
_MAX_TRAILER_LINES = 32
_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_REMOTE_ORIGINS = frozenset(
    {
        "https://pro.lceda.cn",
        "https://pro.easyeda.com",
        "https://lceda.cn",
        "https://easyeda.com",
    }
)


class _PayloadTooLargeError(Exception):
    """Raised when an incoming HTTP request body exceeds _MAX_BODY_BYTES."""


def _extract_host_name(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        if end == -1:
            return ""
        return h[1:end]
    if ":" in h:
        return h.rsplit(":", 1)[0].strip()
    return h


def _validate_origin(origin: str | None) -> tuple[bool, str | None]:
    if origin is None or origin == "":
        return True, None
    cleaned = origin.strip()
    if cleaned.lower() == "null":
        return False, None
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "http" and host in _ALLOWED_HOSTS and not parsed.username and not parsed.password:
        return True, cleaned
    if cleaned in _ALLOWED_REMOTE_ORIGINS:
        return True, cleaned
    return False, None


def _resolve_ui_html_path() -> Path | None:
    override = os.environ.get("JIGCRAFT_UI_HTML", "").strip()
    if override:
        p = Path(override)
        return p if p.exists() and p.is_file() else None
    default_path = Path(__file__).resolve().parents[2] / "eda-extension" / "iframe" / "panel.html"
    return default_path if default_path.exists() and default_path.is_file() else None


def _resolve_viewer3d_js_path() -> Path | None:
    override = os.environ.get("JIGCRAFT_VIEWER3D_JS", "").strip()
    if override:
        p = Path(override)
        return p if p.exists() and p.is_file() else None
    default_path = Path(__file__).resolve().parents[2] / "eda-extension" / "iframe" / "viewer3d.bundle.js"
    return default_path if default_path.exists() and default_path.is_file() else None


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


def _register_multiboard_viewer_bundle(res: Any) -> dict[str, Any] | None:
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
    return {
        "token": token,
        "has_real_3d": bool(real_flags and any(real_flags.values())),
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


class _HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _snapshot_to_dut(snapshot: dict[str, Any]) -> DutIR:
    if (
        isinstance(snapshot, dict)
        and "outline" in snapshot
        and "project_name" in snapshot
        and isinstance(snapshot.get("outline"), dict)
    ):
        dut_ir = DutIR.model_validate(snapshot)
        apply_height_catalog(dut_ir)
        return dut_ir
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf:
        json.dump(snapshot, tf, ensure_ascii=False)
        tmp_path = Path(tf.name)
    try:
        dut_ir = extract_from_snapshot_json(tmp_path)
        apply_height_catalog(dut_ir)
        return dut_ir
    finally:
        tmp_path.unlink(missing_ok=True)


def _build_demo_single_board() -> DutIR:
    """构建开箱即用的单板演示 DutIR（供独立浏览器预览模式体验全模块）。"""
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
        outline=BoardOutline(
            points_mm=[(0.0, 0.0), (60.0, 0.0), (60.0, 40.0), (0.0, 40.0)],
            bbox_mm=(0.0, 0.0, 60.0, 40.0),
            width_mm=60.0,
            height_mm=40.0,
            thickness_mm=1.6,
        ),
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
                height_source="package_table",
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
                height_source="package_table",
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
                height_source="package_table",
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
                height_source="package_table",
            ),
        ],
        pads=pads,
        nets=nets,
    )


def _exec_plan_jig(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
) -> dict[str, Any]:
    raw_nets = data.get("nets")
    if isinstance(raw_nets, str):
        net_list = [n.strip() for n in raw_nets.split(",") if n.strip()] or None
    elif isinstance(raw_nets, list):
        net_list = [str(n).strip() for n in raw_nets if str(n).strip()] or None
    else:
        net_list = None
    probe_type = str(data.get("probe_type", "P75")).upper()
    if probe_type not in {"P100", "P75", "P50"}:
        probe_type = "P75"
    allow_vias = bool(data.get("allow_vias", False))
    allow_downgrade = bool(data.get("allow_downgrade", True))
    gen_3d = bool(data.get("generate_3d", False))
    enclosure_mode = bool(data.get("enclosure_mode", False))
    build_report = bool(data.get("build_report", True))
    margin_mm = float(data.get("margin_mm", 8.0))

    if progress_cb:
        progress_cb("plan_probes", 25, "正在规划探针阵列与镜像 SVG…")
    probe_plan = plan_probes(
        dut,
        target_nets=net_list,
        probe_type=probe_type,  # type: ignore[arg-type]
        allow_vias=allow_vias,
        allow_downgrade=allow_downgrade,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "dut_ir.json").write_text(dut.model_dump_json(indent=2), encoding="utf-8")
    (out_dir / "probe_plan.json").write_text(probe_plan.model_dump_json(indent=2), encoding="utf-8")
    svg_path = out_dir / "overlay_verify.svg"
    render_overlay_svg(dut, probe_plan, svg_path)

    cad_res = None
    intf_res = None
    preview_png_path: Path | None = None
    interference_mm3: float | None = None
    viewer_bundle: dict[str, Any] | None = None
    if gen_3d:
        if progress_cb:
            progress_cb("build_jig", 55, "正在生成 3D 针床与干涉核验…")
        cad_dir = out_dir / "cad_out"
        params = JigParams(margin_mm=margin_mm, enclosure_mode=enclosure_mode)
        cad_res = export_cad_outputs(dut, probe_plan, cad_dir, params)
        preview_png_path = cad_dir / "preview_views.png"
        intf_res = check_interference(
            dut,
            probe_plan,
            cad_res,
            params=params,
            render_png_path=preview_png_path,
        )
        export_solidworks_bundle(dut, probe_plan, cad_res, cad_dir, params)
        (cad_dir / "cad_build.json").write_text(cad_res.model_dump_json(indent=2), encoding="utf-8")
        (cad_dir / "interference_report.json").write_text(
            intf_res.model_dump_json(indent=2), encoding="utf-8"
        )
        interference_mm3 = float(intf_res.total_interference_volume_mm3)
        obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
        viewer_bundle = _register_viewer_bundle(
            dut,
            cad_dir,
            [
                ("bottom", "下托盘/底壳", "#38bdf8", -1.0, cad_res.tray_stl),
                ("top", "上压盖/上壳", "#f59e0b", 1.0, cad_res.lid_stl),
            ],
            obj_text=obj_text,
            obj_zip_b64=obj_zip_b64,
        )

    if build_report:
        if progress_cb:
            progress_cb("report", 85, "正在输出测试脚本与 HTML 报告…")
        pinout = export_pinout_json(probe_plan, out_dir / "pinout.json")
        generate_test_script(dut, probe_plan, out_dir / "test_runner.py")
        generate_html_report(
            dut,
            probe_plan,
            out_dir / "report.html",
            cad_result=cad_res,
            interference_report=intf_res,
            overlay_svg_path=svg_path,
            preview_png_path=preview_png_path,
            pinout_data=pinout,
        )
    if progress_cb:
        progress_cb("done", 100, "单板针床规划完成")
    return {
        "ok": bool(probe_plan.ok and (intf_res.ok if intf_res is not None else True)),
        "kind": "plan_jig",
        "project_name": dut.project_name,
        "board": board,
        "output_dir": str(out_dir.resolve()),
        "probe_count": len(probe_plan.probes),
        "target_net_count": len(probe_plan.target_nets),
        "coverage_ratio": round(float(probe_plan.coverage_ratio), 4),
        "alignment_strategy": probe_plan.alignment_strategy,
        "issues": [iss.model_dump() for iss in probe_plan.issues],
        "overlay_svg_b64": _file_to_b64(svg_path),
        "preview_png": str(preview_png_path.resolve()) if preview_png_path and preview_png_path.exists() else None,
        "preview_png_b64": _file_to_b64(preview_png_path),
        "interference_mm3": interference_mm3,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_gen_form(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
) -> dict[str, Any]:
    custom_recipe_obj = None
    raw_recipe = data.get("custom_recipe")
    if isinstance(raw_recipe, dict):
        try:
            custom_recipe_obj = CustomShellRecipe.model_validate(raw_recipe)
        except Exception as exc:
            raise _HttpError(400, f"invalid custom_recipe: {exc}") from exc
    try:
        params = FormShellParams(
            style=str(data.get("style", "robot")).lower(),  # type: ignore[arg-type]
            custom_recipe=custom_recipe_obj,
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            led_windows=bool(data.get("led_windows", True)),
            generate_mold=bool(data.get("mold", False)),
            mold_target=str(data.get("mold_target", "outer")).lower(),  # type: ignore[arg-type]
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            allow_misaligned_ports=bool(data.get("allow_misaligned_ports", False)),
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            auto_parting_z=bool(data.get("auto_parting_z", False)),
            export_hybrid_step=bool(data.get("export_hybrid_step", False)),
            vent_grille_pro=bool(data.get("vent_grille_pro", False)),
            vent_pattern=str(data.get("vent_pattern", "louver")).lower(),  # type: ignore[arg-type]
            led_light_tubes=bool(data.get("led_light_tubes", False)),
            top_engrave_text=str(data.get("top_engrave_text") or ""),
            battery_door=bool(data.get("battery_door", False)),
            oring_seal_groove=bool(data.get("oring_seal_groove", False)),
            oring_cs_mm=float(data.get("oring_cs_mm", 1.5)),
            oring_compression_pct=float(data.get("oring_compression_pct", 20.0)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    res = generate_form_enclosure(
        dut, out_dir, params, progress_cb=progress_cb, cancel_event=cancel_ev
    )
    form_specs: list[tuple[str, str, str, float, str | Path | None]] = [
        ("bottom", "下壳", "#38bdf8", -1.0, res.bottom_shell_stl),
        ("top", "上壳", "#f59e0b", 1.0, res.top_shell_stl),
    ]
    if res.mold is not None:
        form_specs.append(("mold_bottom", "下模具", "#64748b", -1.6, res.mold.mold_bottom_stl))
        form_specs.append(("mold_top", "上模具", "#94a3b8", 1.6, res.mold.mold_top_stl))
    obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    viewer_bundle = _register_viewer_bundle(
        dut,
        out_dir,
        form_specs,
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
    )
    return {
        "ok": res.ok,
        "kind": "gen_form",
        "project_name": dut.project_name,
        "style_or_mesh": res.style_or_mesh,
        "board": board,
        "output_dir": str(out_dir.resolve()),
        "preview_png": res.preview_png,
        "preview_png_b64": _file_to_b64(res.preview_png),
        "draft_heatmap_png": res.draft_heatmap_png,
        "draft_heatmap_b64": _file_to_b64(res.draft_heatmap_png),
        "draft_report": res.draft_report,
        "assembly_step": res.assembly_step,
        "interference_mm3": res.total_interference_volume_mm3,
        "warnings": res.warnings,
        "dfam_orientations": res.dfam_orientations,
        "exploded_view_png": res.exploded_view_png,
        "mechanical_bom_md": res.mechanical_bom_md,
        "mechanical_bom_csv": res.mechanical_bom_csv,
        "feature_meta": res.feature_meta,
        "boolean_engine": res.boolean_engine,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_ai_shell(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    provider = str(data.get("provider", "replay")).lower()
    mesh_path_raw = data.get("mesh_path")
    mesh_path_final: str | None = None
    image_path_final: str | None = None

    mesh_b64 = data.get("mesh_file_b64")
    if not mesh_b64 and mesh_path_raw:
        raise _HttpError(
            400,
            "server-side mesh_path is disabled on bridge API; upload mesh via mesh_file_b64",
        )
    if provider == "file" and not mesh_b64:
        raise _HttpError(400, "provider='file' requires mesh_file_b64 upload")
    if mesh_b64:
        raw_name = str(data.get("mesh_filename") or "uploaded.glb")
        suffix = Path(raw_name).suffix.lower()
        if suffix not in _ALLOWED_MESH_EXTS:
            raise _HttpError(400, f"unsupported mesh extension: {suffix}")
        try:
            raw_bytes = base64.b64decode(str(mesh_b64), validate=False)
        except Exception as exc:
            raise _HttpError(400, f"invalid mesh base64: {exc}") from exc
        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise _HttpError(413, "mesh file exceeds 30MB limit")
        safe_name = f"upload_{_safe_stem(Path(raw_name).stem)}{suffix}"
        upload_path = out_dir / safe_name
        upload_path.write_bytes(raw_bytes)
        mesh_path_final = str(upload_path.resolve())
        provider = "file"

    img_b64 = data.get("image_b64")
    if img_b64:
        raw_img_name = str(data.get("image_filename") or "concept.png")
        img_suffix = Path(raw_img_name).suffix.lower()
        if img_suffix in _ALLOWED_IMG_EXTS:
            try:
                img_bytes = base64.b64decode(str(img_b64), validate=False)
                if len(img_bytes) <= _MAX_UPLOAD_BYTES:
                    img_path = out_dir / f"concept_{_safe_stem(Path(raw_img_name).stem)}{img_suffix}"
                    img_path.write_bytes(img_bytes)
                    image_path_final = str(img_path.resolve())
            except Exception:
                pass

    try:
        raw_scale = data.get("scale")
        scale_val = float(raw_scale) if raw_scale not in (None, "", 0, "0") else None
        endpoint_raw = data.get("endpoint_url")
        req = MeshGenerationRequest(
            provider=provider,  # type: ignore[arg-type]
            prompt=str(data.get("prompt") or "极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽"),
            image_path=image_path_final,
            mesh_path=mesh_path_final,
            endpoint_url=str(endpoint_raw).strip() if endpoint_raw else None,
            allow_private_endpoint=(os.environ.get("JIGCRAFT_ALLOW_PRIVATE_ENDPOINTS", "").strip() == "1"),
            up_axis="z" if str(data.get("up_axis", "y")).lower() == "z" else "y",
            export_step=bool(data.get("export_step", False)),
        )
        params = FormShellParams(
            auto_repair_mesh=bool(data.get("auto_repair_mesh", True)),
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            scale=scale_val,
            mesh_rotate_z_deg=float(data.get("rotate_z_deg", 0.0)),
            generate_mold=bool(data.get("mold", False)),
            mold_target=str(data.get("mold_target", "outer")).lower(),  # type: ignore[arg-type]
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            auto_parting_z=bool(data.get("auto_parting_z", True)),
            export_hybrid_step=bool(data.get("export_hybrid_step", False)),
            allow_misaligned_ports=bool(data.get("allow_misaligned_ports", False)),
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    res = run_ai_prompt_to_enclosure(
        dut, out_dir, req, params, progress_cb=progress_cb, cancel_event=cancel_ev
    )
    mg = res.mesh_generation
    fr = res.form_result
    ai_specs: list[tuple[str, str, str, float, str | Path | None]] = [
        ("bottom", "下壳", "#38bdf8", -1.0, fr.bottom_shell_stl),
        ("top", "上壳", "#f59e0b", 1.0, fr.top_shell_stl),
    ]
    if fr.mold is not None:
        ai_specs.append(("mold_bottom", "下模具", "#64748b", -1.6, fr.mold.mold_bottom_stl))
        ai_specs.append(("mold_top", "上模具", "#94a3b8", 1.6, fr.mold.mold_top_stl))
    obj_text, obj_zip_b64 = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    viewer_bundle = _register_viewer_bundle(
        dut,
        out_dir,
        ai_specs,
        obj_text=obj_text,
        obj_zip_b64=obj_zip_b64,
    )
    return {
        "ok": fr.ok,
        "kind": "ai_shell",
        "project_name": dut.project_name,
        "board": board,
        "provider": mg.provider,
        "raw_watertight": mg.watertight_raw,
        "faces_raw": mg.faces_raw,
        "vertices_raw": mg.vertices_raw,
        "interference_mm3": fr.total_interference_volume_mm3,
        "boolean_engine": fr.boolean_engine,
        "preview_png": fr.preview_png,
        "preview_png_b64": _file_to_b64(fr.preview_png),
        "exploded_view_png": fr.exploded_view_png,
        "mechanical_bom_csv": fr.mechanical_bom_csv,
        "mechanical_bom_md": fr.mechanical_bom_md,
        "draft_heatmap_b64": _file_to_b64(fr.draft_heatmap_png),
        "draft_report": fr.draft_report,
        "assembly_step": fr.assembly_step,
        "output_dir": str(out_dir.resolve()),
        "warnings": fr.warnings,
        "viewer_bundle": viewer_bundle,
        "files": _collect_artifact_files(out_dir),
    }


def _exec_ai_codegen(
    dut: DutIR,
    board: dict[str, Any],
    data: dict[str, Any],
    out_dir: Path,
    *,
    progress_cb: Any = None,
    cancel_ev: Any = None,
    process_reg: Any = None,
    process_unreg: Any = None,
    initial_code_override: str | None = None,
) -> dict[str, Any]:
    mode = str(data.get("mode", "prompt")).lower()
    prompt = str(data.get("prompt") or "圆角工业盒，带顶部视窗")
    raw_code = data.get("code")
    initial_code = (
        initial_code_override
        if initial_code_override is not None
        else (str(raw_code) if mode == "code" and raw_code is not None else None)
    )
    graft_outer = bool(data.get("graft_outer", False))
    try:
        max_attempts = max(1, min(5, int(data.get("max_attempts", 3) or 3)))
        timeout_sec = max(5.0, min(60.0, float(data.get("timeout_sec", 30.0) or 30.0)))
        simulate_clash = bool(data.get("simulate_clash", False))
        fp = FormShellParams(
            wall_thickness_mm=float(data.get("wall_thickness_mm", 2.2)),
            clearance_mm=float(data.get("clearance_mm", 0.6)),
            fastener_type=str(data.get("fastener_type", "pin")).lower(),  # type: ignore[arg-type]
            vent_grille=bool(data.get("vent_grille", False)),
            vent_grille_pro=bool(data.get("vent_grille_pro", False)),
            led_windows=bool(data.get("led_windows", True)),
            led_light_tubes=bool(data.get("led_light_tubes", False)),
            battery_door=bool(data.get("battery_door", False)),
            oring_seal_groove=bool(data.get("oring_seal_groove", False)),
            generate_mold=bool(data.get("mold", False)),
            mold_mode=str(data.get("mold_mode", "solid")).lower(),  # type: ignore[arg-type]
            mold_type=str(data.get("mold_type", "silicone")).lower(),  # type: ignore[arg-type]
            optimize_print_orientation=bool(data.get("optimize_print_orientation", True)),
        )
    except (ValidationError, ValueError, TypeError) as exc:
        raise _HttpError(400, f"invalid parameters: {exc}") from exc

    loop_res = run_self_healing_codegen(
        dut,
        out_dir,
        prompt=prompt,
        initial_code=initial_code,
        preset=(str(data.get("preset") or "").strip() or None),
        enable_vision_reflection=bool(data.get("enable_vision_reflection", False)),
        graft_outer=graft_outer,
        max_attempts=max_attempts,
        timeout_sec=timeout_sec,
        simulate_clash=simulate_clash,
        form_params=fp,
        cancel_event=cancel_ev,
        progress_cb=progress_cb,
        process_reg=process_reg,
        process_unreg=process_unreg,
    )

    obj_text_cg, obj_zip_cg = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
    attempt_payloads: list[dict[str, Any]] = []
    for att in loop_res.attempts:
        specs: list[tuple[Any, ...]] = []
        if att.bottom_shell_stl:
            specs.append(("bottom", "下壳", "#38bdf8", -1.0, att.bottom_shell_stl))
        if att.top_shell_stl:
            specs.append(("top", "上壳", "#f59e0b", 1.0, att.top_shell_stl))
        if not specs and att.result_stl:
            specs.append(("result", "实体", "#38bdf8", 0.0, att.result_stl))
        if not specs and att.outer_solid_stl:
            specs.append(("outer", "外廓", "#38bdf8", 0.0, att.outer_solid_stl, 0.72, False))
        if att.mold_bottom_stl:
            specs.append(("mold_bottom", "下模具", "#64748b", -1.6, att.mold_bottom_stl))
        if att.mold_top_stl:
            specs.append(("mold_top", "上模具", "#94a3b8", 1.6, att.mold_top_stl, 0.72, False))
        if att.clash_overlay_stl:
            specs.append(("clash", "干涉红区", "#ef4444", 0.0, att.clash_overlay_stl, 0.78, True))

        att_dir = out_dir / f"attempt_{att.attempt_index}"
        att_bundle = (
            _register_viewer_bundle(
                dut,
                att_dir if att_dir.exists() else out_dir,
                specs,
                obj_text=obj_text_cg,
                obj_zip_b64=obj_zip_cg,
            )
            if specs
            else None
        )
        attempt_payloads.append(
            {
                "attempt_index": att.attempt_index,
                "ok": att.ok,
                "stage_failed": att.stage_failed,
                "output_mode": att.output_mode,
                "source": att.source,
                "brep_valid": att.brep_valid,
                "watertight": att.watertight,
                "single_body": att.single_body,
                "interference_mm3": att.interference_mm3,
                "total_volume_mm3": att.total_volume_mm3,
                "interference_delta_mm3": att.interference_delta_mm3,
                "volume_delta_mm3": att.volume_delta_mm3,
                "elapsed_ms": att.elapsed_ms,
                "extents_mm": att.extents_mm,
                "has_clash_overlay": bool(att.clash_overlay_stl),
                "clashes": [c.model_dump() for c in att.clashes],
                "diagnostics": att.diagnostics,
                "code": att.code,
                "code_diff_unified": att.code_diff_unified,
                "code_diff_lines": [d.model_dump() for d in att.code_diff_lines],
                "preview_png": att.preview_png,
                "preview_png_b64": _file_to_b64(att.preview_png),
                "draft_heatmap_b64": _file_to_b64(att.draft_heatmap_png),
                "viewer_bundle": att_bundle,
            }
        )

    final_payload = attempt_payloads[-1] if attempt_payloads else {}
    return {
        "ok": loop_res.ok,
        "kind": "ai_codegen",
        "project_name": dut.project_name,
        "board": board,
        "source": loop_res.source,
        "graft_outer": loop_res.graft_outer,
        "final_attempt_index": loop_res.final_attempt_index,
        "final_code": loop_res.final_code,
        "attempts": attempt_payloads,
        "preview_png": final_payload.get("preview_png"),
        "preview_png_b64": final_payload.get("preview_png_b64", ""),
        "draft_heatmap_b64": final_payload.get("draft_heatmap_b64", ""),
        "viewer_bundle": final_payload.get("viewer_bundle"),
        "output_dir": str(out_dir.resolve()),
        "files": _collect_artifact_files(out_dir),
    }


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:64]
    return cleaned or "dut_pcb"


def _dut_telemetry(dut: DutIR) -> dict[str, Any]:
    sample_nets = sorted(k for k in dut.nets.keys() if k)[:12]
    return {
        "project_name": dut.project_name,
        "width_mm": round(float(dut.outline.width_mm), 2),
        "height_mm": round(float(dut.outline.height_mm), 2),
        "thickness_mm": round(float(dut.outline.thickness_mm), 2),
        "component_count": len(dut.components),
        "pad_count": len(dut.pads),
        "via_count": len(dut.vias),
        "net_count": len(dut.nets),
        "mounting_hole_count": len(dut.mounting_holes),
        "sample_nets": sample_nets,
    }


def _file_to_b64(path: str | Path | None) -> str:
    if not path:
        return ""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return ""
    return base64.b64encode(p.read_bytes()).decode("ascii")


def _file_kind(suffix: str) -> str:
    s = suffix.lower()
    if s in {".step", ".stp"}:
        return "step"
    if s in {".stl", ".3mf"}:
        return "mesh"
    if s == ".epcb2":
        return "epcb2"
    if s in {".svg", ".png"}:
        return "preview"
    if s == ".html":
        return "report"
    if s == ".py":
        return "script"
    return "data"


def _collect_artifact_files(out_dir: Path, limit: int = 24) -> list[dict[str, Any]]:
    if not out_dir.exists():
        return []
    candidates: list[Path] = []
    for p in out_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in _ARTIFACT_EXTS:
            candidates.append(p)
    candidates.sort(key=lambda item: (item.suffix.lower() not in {".step", ".epcb2", ".html", ".svg", ".png"}, item.name.lower()))
    items: list[dict[str, Any]] = []
    for p in candidates[:limit]:
        size_kb = round(p.stat().st_size / 1024.0, 1)
        items.append(
            {
                "name": p.name,
                "path": str(p.resolve()),
                "size_kb": size_kb,
                "kind": _file_kind(p.suffix),
            }
        )
    return items


class _BridgeHandler(BaseHTTPRequestHandler):
    server_version = f"JigCraftBridge/{BRIDGE_VERSION}"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_request_body(self) -> bytes:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks: list[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(_MAX_CHUNK_HEADER_LINE + 1)
                if not line:
                    break
                if len(line) > _MAX_CHUNK_HEADER_LINE or (not line.endswith(b"\n")):
                    raise ValueError("chunk header line exceeds maximum length or is unterminated")
                size_str = line.split(b";", 1)[0].strip()
                if not size_str:
                    continue
                size = int(size_str, 16)
                if size < 0:
                    raise ValueError("negative chunk size")
                if size == 0:
                    for _ in range(_MAX_TRAILER_LINES):
                        trailer = self.rfile.readline(_MAX_CHUNK_HEADER_LINE + 1)
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                total += size
                if total > _MAX_BODY_BYTES:
                    raise _PayloadTooLargeError(f"request body exceeds {_MAX_BODY_BYTES} bytes limit")
                chunks.append(self.rfile.read(size))
                self.rfile.readline(16)
            return b"".join(chunks)
        cl = self.headers.get("Content-Length")
        if cl is not None:
            length = int(cl or "0")
            if length < 0:
                raise ValueError("negative Content-Length")
            if length > _MAX_BODY_BYTES:
                raise _PayloadTooLargeError(f"request body exceeds {_MAX_BODY_BYTES} bytes limit")
            return self.rfile.read(length) if length > 0 else b"{}"
        return b"{}"

    def _cors_headers_for_request(self) -> dict[str, str]:
        ok, allowed_origin = _validate_origin(self.headers.get("Origin"))
        if ok and allowed_origin:
            return {"Access-Control-Allow-Origin": allowed_origin, "Vary": "Origin"}
        return {}

    def _guard_host_and_origin(self) -> bool:
        host_header = self.headers.get("Host") or ""
        if host_header:
            host_name = _extract_host_name(host_header)
            if host_name not in _ALLOWED_HOSTS:
                self._send_json(403, {"ok": False, "error": "forbidden host"}, include_cors=False)
                return False
        origin_ok, _ = _validate_origin(self.headers.get("Origin"))
        if not origin_ok:
            self._send_json(403, {"ok": False, "error": "forbidden origin"}, include_cors=False)
            return False
        return True

    def _send_json(
        self,
        code: int,
        payload: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
        *,
        include_cors: bool = True,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if include_cors:
            for k, v in self._cors_headers_for_request().items():
                self.send_header(k, v)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        code: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
        *,
        include_cors: bool = True,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if include_cors:
            for k, v in self._cors_headers_for_request().items():
                self.send_header(k, v)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _resolve_out_dir(self, data: dict[str, Any], dut: DutIR, subdir: str) -> Path:
        base_root = Path(
            getattr(self.server, "base_out_dir", None)
            or os.environ.get("JIGCRAFT_BRIDGE_OUT")
            or (Path.cwd() / "jigcraft_bridge_out")
        ).resolve()
        raw_out = data.get("output_dir")
        if raw_out:
            candidate = Path(str(raw_out))
            resolved = (candidate if candidate.is_absolute() else (base_root / candidate)).resolve()
        else:
            resolved = (base_root / _safe_stem(dut.project_name) / subdir).resolve()
        if not resolved.is_relative_to(base_root):
            raise ValueError("output_dir escapes bridge base output directory")
        resolved.mkdir(parents=True, exist_ok=True)
        return resolved

    def do_OPTIONS(self) -> None:
        if not self._guard_host_and_origin():
            return
        self.send_response(204)
        for k, v in self._cors_headers_for_request().items():
            self.send_header(k, v)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, j-trace-id, X-JigCraft-Ext-Version")
        self.send_header("Connection", "close")
        self.end_headers()

    def _base_out_root(self) -> Path:
        return Path(
            getattr(self.server, "base_out_dir", None)
            or os.environ.get("JIGCRAFT_BRIDGE_OUT")
            or (Path.cwd() / "jigcraft_bridge_out")
        ).resolve()

    def _extract_assembly_obj3d_map(self, data: Any, assembly: AssemblyIR) -> dict[str, tuple[str | None, str | None]]:
        out: dict[str, tuple[str | None, str | None]] = {}
        raw_boards = data.get("boards") if isinstance(data, dict) else None
        if not isinstance(raw_boards, list):
            return out
        for idx, b in enumerate(assembly.boards):
            item = raw_boards[idx] if idx < len(raw_boards) else None
            snap = item.get("snapshot") if isinstance(item, dict) else None
            pair = _resolve_snapshot_obj3d(snap, b.dut)
            if pair[0] or pair[1]:
                out[b.board_id] = pair
        return out

    def _parse_assembly_payload(self, data: Any) -> AssemblyIR:
        if not isinstance(data, dict):
            raise ValueError("multiboard payload must be a JSON object")
        raw_boards = data.get("boards")
        if not isinstance(raw_boards, list) or len(raw_boards) < 1:
            raise ValueError("boards must be a non-empty list")
        layers: list[BoardLayerSpec] = []
        for idx, item in enumerate(raw_boards):
            if not isinstance(item, dict):
                raise ValueError(f"boards[{idx}] must be an object")
            if isinstance(item.get("dut_ir"), dict):
                dut = DutIR.model_validate(item["dut_ir"])
            elif isinstance(item.get("snapshot"), dict):
                dut = _snapshot_to_dut(item["snapshot"])
            elif isinstance(item.get("dut"), dict):
                dut = DutIR.model_validate(item["dut"])
            else:
                raise ValueError(f"boards[{idx}] must contain 'snapshot' or 'dut_ir'")
            persisted_ov = self._load_overrides(dut.project_uuid or dut.project_name)
            inline_ov = item.get("component_overrides") if isinstance(item.get("component_overrides"), list) else []
            if persisted_ov or inline_ov:
                apply_component_overrides(dut, persisted_ov + inline_ov)
            bid = str(item.get("board_id") or f"board_{idx}").strip() or f"board_{idx}"
            mate_raw = item.get("mate")
            pose_raw = item.get("pose")
            mate = BoardMateRule.model_validate(mate_raw) if isinstance(mate_raw, dict) else None
            pose = BoardPose.model_validate(pose_raw) if isinstance(pose_raw, dict) else None
            layers.append(
                BoardLayerSpec(
                    board_id=bid,
                    label=str(item.get("label") or dut.project_name),
                    role=str(item.get("role") or ("main" if idx == 0 else "daughter")),  # type: ignore[arg-type]
                    mount_target=str(item.get("mount_target") or ("bottom_shell" if idx == 0 else "standoff_stack")),  # type: ignore[arg-type]
                    dut=dut,
                    mate=mate,
                    pose=pose,
                )
            )
        return AssemblyIR(
            assembly_name=str(data.get("assembly_name") or "MultiBoard_Assembly").strip() or "MultiBoard_Assembly",
            boards=layers,
        )

    def _get_job_manager(self) -> JobManager:
        jm = getattr(self.server, "job_manager", None)
        if jm is None:
            jm = JobManager(self._base_out_root(), max_workers=2)
            self.server.job_manager = jm  # type: ignore[attr-defined]
        return jm

    def _overrides_file(self, project_key: str) -> Path:
        ov_dir = (self._base_out_root() / "_overrides").resolve()
        ov_dir.mkdir(parents=True, exist_ok=True)
        return ov_dir / f"{_safe_stem(project_key)}.json"

    def _load_overrides(self, project_key: str) -> list[dict[str, Any]]:
        fp = self._overrides_file(project_key)
        if not fp.exists():
            return []
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            return list(raw.get("overrides") or []) if isinstance(raw, dict) else []
        except Exception:
            return []

    def _save_overrides(self, project_key: str, overrides: list[dict[str, Any]]) -> list[dict[str, Any]]:
        validated = [ComponentOverride.model_validate(o).model_dump() for o in overrides]
        fp = self._overrides_file(project_key)
        fp.write_text(json.dumps({"project": project_key, "overrides": validated}, ensure_ascii=False, indent=2), encoding="utf-8")
        return validated

    def _check_version_gate(self, path_only: str) -> bool:
        if path_only.startswith("/api/"):
            err = _ext_version_upgrade_error(self.headers.get("X-JigCraft-Ext-Version"))
            if err is not None:
                self._send_json(426, err)
                return False
        return True

    def do_GET(self) -> None:
        if not self._guard_host_and_origin():
            return
        parsed_url = urlparse(self.path)
        path_only = parsed_url.path
        if not self._check_version_gate(path_only):
            return
        if path_only == "/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "eprj3-jigcraft",
                    "version": BRIDGE_VERSION,
                    "bridge_version": BRIDGE_VERSION,
                    "api_version": API_VERSION,
                    "min_extension_version": MIN_EXTENSION_VERSION,
                    "endpoints": _ENDPOINTS,
                },
            )
            return
        if path_only == "/ui/meta":
            ui_path = _resolve_ui_html_path()
            if ui_path is None:
                self._send_json(404, {"ok": False, "error": "panel.html not found"})
                return
            raw = ui_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()[:16]
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": BRIDGE_VERSION,
                    "bridge_version": BRIDGE_VERSION,
                    "api_version": API_VERSION,
                    "min_extension_version": MIN_EXTENSION_VERSION,
                    "sha256": digest,
                    "bytes": len(raw),
                },
                extra_headers={"Cache-Control": "no-store"},
            )
            return
        if path_only == "/api/component-overrides":
            qs = parse_qs(parsed_url.query)
            project_key = (qs.get("project") or [""])[0].strip()
            self._send_json(
                200,
                {"ok": True, "project": project_key, "overrides": self._load_overrides(project_key) if project_key else []},
            )
            return
        if path_only == "/api/height-catalog":
            cat = load_height_catalog()
            self._send_json(
                200,
                {
                    "ok": True,
                    "path": str(get_height_catalog_path()),
                    **cat,
                },
            )
            return
        if path_only == "/api/demo-board":
            demo_dut = _build_demo_single_board()
            self._send_json(200, {"ok": True, "dut_ir": demo_dut.model_dump(), "board": _dut_telemetry(demo_dut)})
            return
        if path_only == "/api/multiboard/demo":
            self._send_json(200, {"ok": True, **build_demo_multiboard_payload()})
            return
        if path_only == "/api/jobs":
            jm = self._get_job_manager()
            self._send_json(200, {"ok": True, "jobs": jm.list_jobs()})
            return
        if path_only.startswith("/api/jobs/"):
            rest = path_only[len("/api/jobs/") :].strip("/")
            parts = rest.split("/")
            job_id = parts[0] if parts else ""
            if not re.match(r"^[A-Za-z0-9_-]{4,64}$", job_id):
                self._send_json(400, {"ok": False, "error": "invalid job_id"})
                return
            jm = self._get_job_manager()
            if len(parts) == 1:
                job = jm.get_job(job_id, include_result=True)
                if job is None:
                    self._send_json(404, {"ok": False, "error": "job not found"})
                    return
                self._send_json(200, {"ok": True, "job": job})
                return
            if len(parts) == 2 and parts[1] == "thumb":
                thumb = jm.get_thumbnail_path(job_id)
                if thumb is None:
                    self._send_json(404, {"ok": False, "error": "thumbnail not found"})
                    return
                self._send_bytes(200, thumb.read_bytes(), "image/png", extra_headers={"Cache-Control": "no-store"})
                return
            if len(parts) == 2 and parts[1] == "events":
                sub_q = jm.subscribe(job_id)
                if sub_q is None:
                    self._send_json(404, {"ok": False, "error": "job not found"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                for k, v in self._cors_headers_for_request().items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    import queue as _q

                    while True:
                        try:
                            pkt = sub_q.get(timeout=10.0)
                        except _q.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            continue
                        if pkt is None:
                            break
                        ev_name = str(pkt.get("event") or "progress")
                        payload = json.dumps(pkt.get("data") or {}, ensure_ascii=False)
                        self.wfile.write(f"event: {ev_name}\ndata: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    jm.unsubscribe(job_id, sub_q)
                return
        if path_only == "/ui":
            ui_path = _resolve_ui_html_path()
            if ui_path is None:
                self._send_json(404, {"ok": False, "error": "panel.html not found"})
                return
            raw = ui_path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()[:16]
            self._send_bytes(
                200,
                raw,
                "text/html; charset=utf-8",
                extra_headers={
                    "Cache-Control": "no-store",
                    "Access-Control-Expose-Headers": "X-JigCraft-UI-Hash",
                    "X-JigCraft-UI-Hash": digest,
                },
            )
            return
        if path_only in {"/ui/viewer3d.js", "/viewer3d.bundle.js"}:
            js_path = _resolve_viewer3d_js_path()
            if js_path is None:
                self._send_json(404, {"ok": False, "error": "viewer3d.bundle.js not found"})
                return
            raw = js_path.read_bytes()
            self._send_bytes(
                200,
                raw,
                "application/javascript; charset=utf-8",
                extra_headers={"Cache-Control": "no-store"},
            )
            return
        if path_only == "/api/viewer-mesh":
            qs = parse_qs(parsed_url.query)
            token = (qs.get("token") or [""])[0].strip()
            part = (qs.get("part") or [""])[0].strip()
            encoding = (qs.get("encoding") or [""])[0].strip().lower()
            if not token or not part or "/" in part or "\\" in part or ".." in part:
                self._send_json(404, {"ok": False, "error": "mesh token or part not found"})
                return
            with _VIEWER_LOCK:
                bundle = _VIEWER_BUNDLES.get(token)
                target = bundle.get(part) if bundle else None
            if target is None or not target.exists() or not target.is_file():
                self._send_json(404, {"ok": False, "error": "mesh token or part not found"})
                return
            raw = target.read_bytes()
            fmt = "glb" if target.suffix.lower() == ".glb" else "stl"
            if encoding == "base64":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "part": part,
                        "format": fmt,
                        "bytes": len(raw),
                        "b64": base64.b64encode(raw).decode("ascii"),
                    },
                    extra_headers={"Cache-Control": "no-store"},
                )
            else:
                mime = "model/gltf-binary" if fmt == "glb" else "application/octet-stream"
                self._send_bytes(
                    200,
                    raw,
                    mime,
                    extra_headers={"Cache-Control": "no-store"},
                )
            return
        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})

    def do_POST(self) -> None:
        if not self._guard_host_and_origin():
            return
        if not self._check_version_gate(urlparse(self.path).path):
            return
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            self._send_json(415, {"ok": False, "error": "Content-Type must be application/json"})
            return
        try:
            self._handle_post()
        except _PayloadTooLargeError as exc:
            self._send_json(413, {"ok": False, "error": str(exc)})
        except (ValidationError, ValueError, TypeError) as exc:
            self._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"internal server error: {exc}"})

    def _handle_post(self) -> None:
        try:
            raw = self._read_request_body()
        except _PayloadTooLargeError:
            raise
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid request body: {exc}"})
            return
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid JSON body: {exc}"})
            return

        if self.path.startswith("/api/jobs/") and self.path.endswith("/cancel"):
            job_id = self.path[len("/api/jobs/") : -len("/cancel")].strip("/")
            jm = self._get_job_manager()
            cancelled = jm.cancel(job_id)
            if cancelled is None:
                self._send_json(404, {"ok": False, "error": "job not found"})
                return
            self._send_json(200, {"ok": True, "job": cancelled})
            return

        if self.path == "/api/component-overrides":
            project_key = str((data or {}).get("project") or (data or {}).get("project_name") or "").strip()
            if not project_key:
                self._send_json(400, {"ok": False, "error": "missing project key"})
                return
            raw_ovs = (data or {}).get("overrides") or []
            if not isinstance(raw_ovs, list):
                self._send_json(400, {"ok": False, "error": "overrides must be a list"})
                return
            saved = self._save_overrides(project_key, raw_ovs)
            save_to_catalog = bool((data or {}).get("save_to_catalog", True))
            catalog_updated = 0
            if save_to_catalog and saved:
                cat_res = upsert_catalog_entries(saved)
                catalog_updated = int(cat_res.get("updated_keys", 0))
            self._send_json(
                200,
                {
                    "ok": True,
                    "project": project_key,
                    "overrides": saved,
                    "catalog_updated": catalog_updated,
                },
            )
            return

        if self.path == "/api/height-catalog":
            action = str((data or {}).get("action") or "upsert").strip().lower()
            if action == "delete":
                key_type = str((data or {}).get("key_type") or "footprint").strip().lower()
                if key_type not in {"supplier_id", "footprint"}:
                    self._send_json(400, {"ok": False, "error": "key_type must be supplier_id or footprint"})
                    return
                key = str((data or {}).get("key") or "").strip()
                if not key:
                    self._send_json(400, {"ok": False, "error": "missing key"})
                    return
                deleted = delete_catalog_entry(key_type, key)  # type: ignore[arg-type]
                cat = load_height_catalog()
                self._send_json(200, {"ok": True, "deleted": deleted, "path": str(get_height_catalog_path()), **cat})
                return
            raw_entries = (data or {}).get("entries")
            if raw_entries is None and isinstance(data, dict) and ("supplier_id" in data or "footprint" in data):
                raw_entries = [data]
            if not isinstance(raw_entries, list):
                self._send_json(400, {"ok": False, "error": "entries must be a list"})
                return
            cat_res = upsert_catalog_entries(raw_entries)
            self._send_json(200, {"ok": True, **cat_res})
            return

        if self.path == "/api/open-dir":
            raw_path = str((data or {}).get("path") or "").strip() if isinstance(data, dict) else ""
            if not raw_path:
                self._send_json(400, {"ok": False, "error": "missing path"})
                return
            root = self._base_out_root().resolve()
            target = Path(raw_path).resolve()
            if target != root and root not in target.parents:
                self._send_json(403, {"ok": False, "error": "path outside bridge output directory"})
                return
            if not target.exists():
                self._send_json(404, {"ok": False, "error": "path not found"})
                return
            if target.is_file():
                target = target.parent
            if os.environ.get("JIGCRAFT_DISABLE_OS_OPEN", "").strip() == "1":
                self._send_json(200, {"ok": True, "opened": str(target), "dry_run": True})
                return
            try:
                if sys.platform == "win32":
                    os.startfile(str(target))  # type: ignore[attr-defined]
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(target)])
                else:
                    subprocess.Popen(["xdg-open", str(target)])
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"open-dir failed: {exc}"})
                return
            self._send_json(200, {"ok": True, "opened": str(target)})
            return

        if self.path == "/api/export-carrier-fab":
            stem = _safe_stem(str((data or {}).get("stem") or "carrier_pcb"))
            carrier_uuid = (data or {}).get("carrier_pcb_uuid")
            requested_sid = str((data or {}).get("session_id") or "").strip()
            out_dir = self._base_out_root() / stem / "carrier_fab"
            out_dir.mkdir(parents=True, exist_ok=True)
            try:
                client = LcedaClient.auto_detect()
                sessions = [
                    s for s in client.session_list()
                    if str(s.get("status") or "").lower() not in {"closed", "error"}
                ]
                chosen = None
                if requested_sid:
                    chosen = next((s for s in sessions if str(s.get("sessionId")) == requested_sid), None)
                if chosen is None:
                    chosen = next((s for s in sessions if s.get("path")), sessions[0] if sessions else None)
                sid = str(chosen["sessionId"]) if chosen else client.open_session(headless=False)
                opened = chosen is None
                try:
                    res = export_carrier_fab_pack(
                        client,
                        sid,
                        out_dir,
                        stem=stem,
                        carrier_pcb_uuid=str(carrier_uuid) if carrier_uuid else None,
                    )
                finally:
                    if opened:
                        client.close_session(sid, destroy=True)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"export-carrier-fab failed: {exc}"})
                return
            self._send_json(200, res)
            return

        if self.path == "/api/multiboard/check":
            assembly = self._parse_assembly_payload(data)
            margin = float((data or {}).get("safety_margin_mm", 1.0))
            report = check_stackup_clearance(assembly, safety_margin_mm=margin)
            self._send_json(200, {"ok": report.ok, "report": report.model_dump()})
            return

        if self.path == "/api/multiboard/generate":
            assembly = self._parse_assembly_payload(data)
            mp = MultiBoardShellParams(
                style=str((data or {}).get("style", "box_rounded")).lower(),  # type: ignore[arg-type]
                wall_thickness_mm=float((data or {}).get("wall_thickness_mm", 2.2)),
                clearance_mm=float((data or {}).get("clearance_mm", 0.8)),
                fastener_type=str((data or {}).get("fastener_type", "m2_insert")).lower(),  # type: ignore[arg-type]
                led_windows=bool((data or {}).get("led_windows", True)),
                semantic_cutouts=bool((data or {}).get("semantic_cutouts", True)),
                vent_grille_pro=bool((data or {}).get("vent_grille_pro", False)),
                top_engrave_text=str((data or {}).get("top_engrave_text") or ""),
                safety_margin_mm=float((data or {}).get("safety_margin_mm", 1.0)),
                auto_fix_standoff=bool((data or {}).get("auto_fix_standoff", False)),
            )
            stem = _safe_stem(assembly.assembly_name)
            out_dir_mb = self._base_out_root() / stem / "multiboard_shell"
            mb_obj_map = self._extract_assembly_obj3d_map(data, assembly)
            res_mb = generate_multiboard_enclosure(
                assembly, out_dir_mb, mp, board_obj3d_map=mb_obj_map
            )
            vb_mb = _register_multiboard_viewer_bundle(res_mb)
            self._send_json(
                200,
                {
                    "ok": res_mb.ok,
                    "result": res_mb.model_dump(),
                    "output_dir": str(out_dir_mb.resolve()),
                    "preview_png": res_mb.preview_png,
                    "preview_png_b64": _file_to_b64(res_mb.preview_png),
                    "exploded_view_png": res_mb.exploded_view_png,
                    "exploded_view_png_b64": _file_to_b64(res_mb.exploded_view_png),
                    "mechanical_bom_rows": res_mb.mechanical_bom_rows,
                    "viewer_bundle": vb_mb,
                    "files": _collect_artifact_files(out_dir_mb),
                },
            )
            return

        if self.path == "/api/jobs":
            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error": "job payload must be an object"})
                return
            kind = str(data.get("kind") or "").strip().lower()
            if kind not in {"ai_codegen", "ai_shell", "gen_form", "plan_jig", "multiboard_shell"}:
                self._send_json(400, {"ok": False, "error": f"unsupported job kind: {kind}"})
                return
            if kind == "multiboard_shell":
                try:
                    assembly_job = self._parse_assembly_payload(data)
                except Exception as exc:
                    self._send_json(422, {"ok": False, "error": f"multiboard payload invalid: {exc}"})
                    return
                jm = self._get_job_manager()
                stem_mb = _safe_stem(assembly_job.assembly_name)
                out_dir_mb_job = self._base_out_root() / stem_mb / "job_multiboard_shell"
                job_data_mb = dict(data)

                def _mb_worker(
                    _jid: str,
                    cancel_ev: threading.Event,
                    progress_cb: Any,
                    _reg: Any,
                    _unreg: Any,
                ) -> dict[str, Any]:
                    progress_cb("align", 25, "对齐多板坐标并检测板间净空")
                    if cancel_ev.is_set():
                        raise RuntimeError("cancelled")
                    mp_j = MultiBoardShellParams(
                        style=str(job_data_mb.get("style", "box_rounded")).lower(),  # type: ignore[arg-type]
                        wall_thickness_mm=float(job_data_mb.get("wall_thickness_mm", 2.2)),
                        clearance_mm=float(job_data_mb.get("clearance_mm", 0.8)),
                        fastener_type=str(job_data_mb.get("fastener_type", "m2_insert")).lower(),  # type: ignore[arg-type]
                        led_windows=bool(job_data_mb.get("led_windows", True)),
                        semantic_cutouts=bool(job_data_mb.get("semantic_cutouts", True)),
                        vent_grille_pro=bool(job_data_mb.get("vent_grille_pro", False)),
                        top_engrave_text=str(job_data_mb.get("top_engrave_text") or ""),
                        safety_margin_mm=float(job_data_mb.get("safety_margin_mm", 1.0)),
                        auto_fix_standoff=bool(job_data_mb.get("auto_fix_standoff", False)),
                    )
                    progress_cb("build", 60, "构建水密多板外壳、爆炸图与铜柱 BOM")
                    mb_obj_map_j = self._extract_assembly_obj3d_map(job_data_mb, assembly_job)
                    res_j = generate_multiboard_enclosure(
                        assembly_job, out_dir_mb_job, mp_j, board_obj3d_map=mb_obj_map_j
                    )
                    vb_j = _register_multiboard_viewer_bundle(res_j)
                    progress_cb("done", 100, "完成多板装配校核")
                    return {
                        "ok": res_j.ok,
                        "kind": "multiboard_shell",
                        "project_name": assembly_job.assembly_name,
                        "output_dir": str(out_dir_mb_job.resolve()),
                        "result": res_j.model_dump(),
                        "preview_png": res_j.preview_png,
                        "preview_png_b64": _file_to_b64(res_j.preview_png),
                        "exploded_view_png": res_j.exploded_view_png,
                        "exploded_view_png_b64": _file_to_b64(res_j.exploded_view_png),
                        "mechanical_bom_rows": res_j.mechanical_bom_rows,
                        "viewer_bundle": vb_j,
                        "files": _collect_artifact_files(out_dir_mb_job),
                    }

                rec = jm.submit(
                    kind="multiboard_shell",
                    project_name=assembly_job.assembly_name,
                    prompt=f"{assembly_job.assembly_name} ({len(assembly_job.boards)} boards)",
                    worker_fn=_mb_worker,
                )
                self._send_json(202, {"ok": True, "job": rec})
                return
            snap = data.get("snapshot")
            if not isinstance(snap, dict):
                self._send_json(400, {"ok": False, "error": "snapshot payload must be a JSON object"})
                return
            try:
                dut_job = _snapshot_to_dut(snap)
                persisted_ov = self._load_overrides(dut_job.project_uuid or dut_job.project_name)
                inline_ov = data.get("component_overrides") if isinstance(data.get("component_overrides"), list) else []
                apply_component_overrides(dut_job, persisted_ov + inline_ov)
            except Exception as exc:
                self._send_json(422, {"ok": False, "error": f"snapshot extraction failed: {exc}"})
                return
            jm = self._get_job_manager()
            prompt_str = str(data.get("prompt") or "")
            resume_job_id = str(data.get("resume_from_job_id") or "").strip()
            resume_attempt = data.get("resume_attempt_index")
            initial_code_override: str | None = None
            if resume_job_id and resume_attempt is not None:
                initial_code_override = jm.get_attempt_code(resume_job_id, int(resume_attempt))
            out_dir_job = self._resolve_out_dir(data, dut_job, f"job_{kind}")
            job_data = dict(data)

            board_job = _dut_telemetry(dut_job)

            def _worker(
                _jid: str,
                cancel_ev: threading.Event,
                progress_cb: Any,
                reg_proc: Any,
                unreg_proc: Any,
            ) -> dict[str, Any]:
                if kind == "gen_form":
                    return _exec_gen_form(
                        dut_job, board_job, job_data, out_dir_job,
                        progress_cb=progress_cb, cancel_ev=cancel_ev,
                    )
                if kind == "ai_codegen":
                    return _exec_ai_codegen(
                        dut_job, board_job, job_data, out_dir_job,
                        progress_cb=progress_cb, cancel_ev=cancel_ev,
                        process_reg=reg_proc, process_unreg=unreg_proc,
                        initial_code_override=initial_code_override,
                    )
                if kind == "ai_shell":
                    return _exec_ai_shell(
                        dut_job, board_job, job_data, out_dir_job,
                        progress_cb=progress_cb, cancel_ev=cancel_ev,
                    )
                return _exec_plan_jig(
                    dut_job, board_job, job_data, out_dir_job, progress_cb=progress_cb,
                )

            rec = jm.submit(kind, _worker, project_name=dut_job.project_name, prompt=prompt_str)  # type: ignore[arg-type]
            self._send_json(
                202,
                {
                    "ok": True,
                    "job_id": rec["job_id"],
                    "status": rec["status"],
                    "status_url": f"/api/jobs/{rec['job_id']}",
                    "events_url": f"/api/jobs/{rec['job_id']}/events",
                },
            )
            return

        if self.path == "/api/parse-recipe":
            prompt = str(data.get("prompt", "")) if isinstance(data, dict) else ""
            try:
                parsed = parse_prompt_to_recipe(prompt)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"parse-recipe failed: {exc}"})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "recipe": parsed.recipe.model_dump(),
                    "fastener_type": parsed.fastener_type,
                    "vent_grille": parsed.vent_grille,
                    "generate_mold": parsed.generate_mold,
                    "source": parsed.source,
                    "matched_notes": parsed.matched_notes,
                },
            )
            return

        snapshot = data.get("snapshot") if isinstance(data, dict) and "snapshot" in data else data
        if not isinstance(snapshot, dict):
            self._send_json(400, {"ok": False, "error": "snapshot payload must be a JSON object"})
            return

        try:
            dut = _snapshot_to_dut(snapshot)
            if isinstance(data, dict):
                persisted_ov = self._load_overrides(dut.project_uuid or dut.project_name)
                inline_ov = data.get("component_overrides") if isinstance(data.get("component_overrides"), list) else []
                apply_component_overrides(dut, persisted_ov + inline_ov)
        except Exception as exc:
            self._send_json(422, {"ok": False, "error": f"snapshot extraction failed: {exc}"})
            return

        board = _dut_telemetry(dut)

        if self.path == "/api/inspect":
            self._send_json(200, {"ok": True, "project_name": dut.project_name, "board": board})
            return

        if self.path == "/api/audit":
            try:
                report = audit_dut(dut)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"audit failed: {exc}"})
                return
            highlight_designators = sorted({f.designator for f in report.findings if f.designator})
            self._send_json(
                200,
                {
                    "ok": report.passed,
                    "project_name": report.project_name,
                    "project_key": dut.project_uuid or dut.project_name,
                    "board": board,
                    "error_count": report.error_count,
                    "warning_count": report.warning_count,
                    "highlight_designators": highlight_designators,
                    "issues": [f.model_dump() for f in report.findings],
                    "uncertain_components": report.uncertain_components,
                    "height_summary": report.height_summary,
                },
            )
            return

        if self.path == "/api/plan-jig":
            out_dir = self._resolve_out_dir(data, dut, "dft_jig")
            try:
                resp = _exec_plan_jig(dut, board, data, out_dir)
            except _HttpError as exc:
                self._send_json(exc.status, {"ok": False, "error": exc.message})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"plan-jig failed: {exc}"})
                return
            self._send_json(200, resp)
            return

        if self.path == "/api/plan-carrier-pcb":
            out_dir = self._resolve_out_dir(data, dut, "carrier_pcb")
            raw_nets = data.get("nets")
            if isinstance(raw_nets, str):
                net_list = [n.strip() for n in raw_nets.split(",") if n.strip()] or None
            elif isinstance(raw_nets, list):
                net_list = [str(n).strip() for n in raw_nets if str(n).strip()] or None
            else:
                net_list = None
            probe_type = str(data.get("probe_type", "P75")).upper()
            if probe_type not in {"P100", "P75", "P50"}:
                probe_type = "P75"
            allow_vias = bool(data.get("allow_vias", False))
            allow_downgrade = bool(data.get("allow_downgrade", True))
            try:
                margin_mm = float(data.get("margin_mm", 8.0))
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
                return
            outline_mode = "rect" if str(data.get("outline_mode", "polygon")).lower() == "rect" else "polygon"
            breakout_tpl = str(data.get("breakout_template", "header_254")).lower()
            if breakout_tpl not in {"header_254", "xh_254", "typec_debug", "bnc_banana"}:
                breakout_tpl = "header_254"
            enable_gnd_pour = bool(data.get("enable_gnd_pour", True))
            run_autoroute = bool(data.get("run_autoroute", True))
            raw_carrier_name = data.get("carrier_name")
            carrier_name = str(raw_carrier_name).strip() if raw_carrier_name else None
            try:
                probe_plan = plan_probes(
                    dut,
                    target_nets=net_list,
                    probe_type=probe_type,  # type: ignore[arg-type]
                    allow_vias=allow_vias,
                    allow_downgrade=allow_downgrade,
                )
                if not probe_plan.probes:
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "未找到可放置的镜像测试探针，请先开启允许过孔/自动降级或检查底面露铜焊盘",
                            "issues": [iss.model_dump() for iss in probe_plan.issues],
                        },
                    )
                    return
                geom, eda_args = prepare_carrier_pcb_args(
                    dut,
                    probe_plan,
                    carrier_name=carrier_name,
                    margin_mm=margin_mm,
                    run_autoroute=run_autoroute,
                    outline_mode=outline_mode,  # type: ignore[arg-type]
                    breakout_template=breakout_tpl,  # type: ignore[arg-type]
                    enable_gnd_pour=enable_gnd_pour,
                )
                svg_path = out_dir / "carrier_overlay_verify.svg"
                render_overlay_svg(dut, probe_plan, svg_path)
                (out_dir / "carrier_plan_args.json").write_text(
                    json.dumps(eda_args, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"plan-carrier-pcb failed: {exc}"})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "project_name": dut.project_name,
                    "board": board,
                    "carrier_name": eda_args["carrierName"],
                    "carrier_bbox_mm": geom["carrier_bbox_mm"],
                    "outline_mode": geom["outline_mode"],
                    "probe_count": len(probe_plan.probes),
                    "mounting_holes_mm": geom["mh_coords_mm"],
                    "eda_args": eda_args,
                    "overlay_svg_b64": _file_to_b64(svg_path),
                    "output_dir": str(out_dir.resolve()),
                    "issues": [iss.model_dump() for iss in probe_plan.issues],
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        if self.path == "/api/panel-dft":
            out_dir = self._resolve_out_dir(data, dut, "panel_dft")
            probe_type = str(data.get("probe_type", "P75")).upper()
            if probe_type not in {"P100", "P75", "P50"}:
                probe_type = "P75"
            try:
                cols = max(1, min(6, int(data.get("cols", 2))))
                rows = max(1, min(6, int(data.get("rows", 2))))
                gap_x_mm = float(data.get("gap_x_mm", 3.0))
                gap_y_mm = float(data.get("gap_y_mm", 3.0))
                rail_y_mm = float(data.get("rail_y_mm", 5.0))
                gen_3d = bool(data.get("generate_3d", False))
                res = build_panel_dft_bundle(
                    dut,
                    out_dir,
                    cols=cols,
                    rows=rows,
                    gap_x_mm=gap_x_mm,
                    gap_y_mm=gap_y_mm,
                    rail_y_mm=rail_y_mm,
                    probe_type=probe_type,  # type: ignore[arg-type]
                    generate_3d=gen_3d,
                )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"panel-dft failed: {exc}"})
                return
            self._send_json(
                200,
                {
                    "ok": bool(res.ok),
                    "project_name": dut.project_name,
                    "board": board,
                    "cols": res.cols,
                    "rows": res.rows,
                    "slot_count": res.slot_count,
                    "panel_width_mm": res.panel_width_mm,
                    "panel_height_mm": res.panel_height_mm,
                    "total_probes": res.total_probes,
                    "probes_per_slot": res.probes_per_slot,
                    "overlay_svg_b64": _file_to_b64(res.panel_overlay_svg),
                    "output_dir": str(out_dir.resolve()),
                    "warnings": res.warnings,
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        if self.path == "/api/gen-form":
            out_dir = self._resolve_out_dir(data, dut, "form_shell")
            try:
                resp = _exec_gen_form(dut, board, data, out_dir)
            except _HttpError as exc:
                self._send_json(exc.status, {"ok": False, "error": exc.message})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"form generation failed: {exc}"})
                return
            self._send_json(200, resp)
            return

        if self.path == "/api/gen-shell":
            out_dir = self._resolve_out_dir(data, dut, "native_shell")
            shell_type = "DRAWER" if str(data.get("shell_type", "T&B")).upper() == "DRAWER" else "T&B"
            raw_margin = data.get("margin_mm")
            try:
                margin_mm = float(raw_margin) if raw_margin not in (None, "") else None
                raw_inner_h = data.get("enclosure_inner_height_mm")
                inner_h = float(raw_inner_h) if raw_inner_h not in (None, "") else None
                validate = bool(data.get("validate", True))
                out_epcb2 = out_dir / "native_shell.epcb2"
                params = JigParams(
                    margin_mm=margin_mm if margin_mm is not None else 8.0,
                    enclosure_mode=margin_mm is None,
                    enclosure_inner_height_mm=inner_h,
                )
            except (ValidationError, ValueError, TypeError) as exc:
                self._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
                return
            try:
                res = export_native_shell_epcb2(
                    dut,
                    out_epcb2,
                    params=params,
                    shell_type=shell_type,  # type: ignore[arg-type]
                    validate=validate,
                )
            except LcedaCliError as exc:
                # 校验器缺失或失败时先保证离线文件仍落盘，并明确返回 validation_ok=False
                try:
                    res = export_native_shell_epcb2(
                        dut,
                        out_epcb2,
                        params=params,
                        shell_type=shell_type,  # type: ignore[arg-type]
                        validate=False,
                    )
                except Exception as inner_exc:
                    self._send_json(500, {"ok": False, "error": f"native shell failed: {inner_exc}"})
                    return
                self._send_json(
                    200,
                    {
                        "ok": False,
                        "project_name": dut.project_name,
                        "board": board,
                        "epcb2_path": res.epcb2_path,
                        "shell_type": res.shell_type,
                        "crease_count": res.crease_count,
                        "slot_count": res.slot_count,
                        "entity_count": res.entity_count,
                        "validated": True,
                        "validation_ok": False,
                        "validation_summary": {"error": exc.message, "code": exc.code},
                        "output_dir": str(out_dir.resolve()),
                        "files": _collect_artifact_files(out_dir),
                    },
                )
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"native shell failed: {exc}"})
                return

            overall_ok = True if not validate else bool(res.validation_ok)
            self._send_json(
                200,
                {
                    "ok": overall_ok,
                    "project_name": dut.project_name,
                    "board": board,
                    "epcb2_path": res.epcb2_path,
                    "shell_type": res.shell_type,
                    "crease_count": res.crease_count,
                    "slot_count": res.slot_count,
                    "entity_count": res.entity_count,
                    "validated": res.validated,
                    "validation_ok": res.validation_ok,
                    "validation_summary": res.validation_summary,
                    "output_dir": str(out_dir.resolve()),
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        if self.path == "/api/ai-shell":
            out_dir = self._resolve_out_dir(data, dut, "ai_shell")
            try:
                resp = _exec_ai_shell(dut, board, data, out_dir)
            except _HttpError as exc:
                self._send_json(exc.status, {"ok": False, "error": exc.message})
                return
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": f"invalid ai-shell request: {exc}"})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"ai-shell failed: {exc}"})
                return
            self._send_json(200, resp)
            return

        if self.path == "/api/ai-codegen":
            out_dir = self._resolve_out_dir(data, dut, "ai_codegen")
            try:
                resp = _exec_ai_codegen(dut, board, data, out_dir)
            except _HttpError as exc:
                self._send_json(exc.status, {"ok": False, "error": exc.message})
                return
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"ai-codegen failed: {exc}"})
                return
            self._send_json(200, resp)
            return

        if self.path == "/api/sync-dxf":
            out_dir = self._resolve_out_dir(data, dut, "dxf_sync")
            dxf_b64 = data.get("dxf_b64")
            raw_dxf_name = str(data.get("dxf_filename") or "modified_layout.dxf")
            suffix = Path(raw_dxf_name).suffix.lower()
            if suffix != ".dxf":
                self._send_json(400, {"ok": False, "error": f"仅支持 .dxf 文件，当前为: {suffix or '(无后缀)'}"})
                return
            if not dxf_b64:
                self._send_json(400, {"ok": False, "error": "缺少 dxf_b64 文件内容"})
                return
            try:
                dxf_bytes = base64.b64decode(str(dxf_b64), validate=True)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"dxf_b64 解码失败: {exc}"})
                return
            if len(dxf_bytes) > _MAX_DXF_BYTES:
                self._send_json(413, {"ok": False, "error": "DXF 文件超过 10MB 限制"})
                return
            dxf_path = out_dir / f"upload_{_safe_stem(Path(raw_dxf_name).stem)}.dxf"
            dxf_path.write_bytes(dxf_bytes)
            regen_3d = bool(data.get("regenerate_3d", True))
            raw_clone = data.get("clone_name")
            clone_name = str(raw_clone).strip() if raw_clone else None
            try:
                res = sync_dxf_to_lceda(
                    None,
                    None,
                    dut,
                    dxf_path,
                    out_dir,
                    clone_name=clone_name,
                    regenerate_3d=regen_3d,
                )
                updated_ir = DutIR.model_validate_json(Path(res.updated_ir_path).read_text(encoding="utf-8")) if res.updated_ir_path else dut
                live_apply_args = prepare_dxf_clone_args(updated_ir, clone_name=clone_name, project_uuid=dut.project_uuid)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"sync-dxf failed: {exc}"})
                return

            preview_png_path: Path | None = None
            viewer_bundle: dict[str, Any] | None = None
            if res.regenerated_cad_dir:
                cad_dir = Path(res.regenerated_cad_dir)
                p_png = cad_dir / "preview_views.png"
                if p_png.exists():
                    preview_png_path = p_png
                obj_text_dxf, obj_zip_dxf = _resolve_snapshot_obj3d(data.get("snapshot"), dut)
                viewer_bundle = _register_viewer_bundle(
                    updated_ir,
                    cad_dir,
                    [
                        ("bottom", "改版下托盘", "#38bdf8", -1.0, cad_dir / "tray.stl"),
                        ("top", "改版上压盖", "#f59e0b", 1.0, cad_dir / "lid.stl"),
                    ],
                    obj_text=obj_text_dxf,
                    obj_zip_b64=obj_zip_dxf,
                )
            highlight_designators = sorted(
                {v.designator for v in res.diff.clearance_violations if v.designator}
            )
            self._send_json(
                200,
                {
                    "ok": bool(res.ok),
                    "project_name": dut.project_name,
                    "board": board,
                    "diff": res.diff.model_dump(),
                    "highlight_designators": highlight_designators,
                    "live_apply_args": live_apply_args,
                    "preview_png_b64": _file_to_b64(preview_png_path),
                    "viewer_bundle": viewer_bundle,
                    "output_dir": str(out_dir.resolve()),
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})


def create_bridge_server(
    host: str = "127.0.0.1",
    port: int = 18765,
    *,
    base_out_dir: str | Path | None = None,
) -> ThreadingHTTPServer:
    """创建仅绑定本地环回地址的轻量 HTTP 桥接服务。"""
    srv = ThreadingHTTPServer((host, port), _BridgeHandler)
    root = Path(
        base_out_dir or os.environ.get("JIGCRAFT_BRIDGE_OUT") or (Path.cwd() / "jigcraft_bridge_out")
    ).resolve()
    srv.base_out_dir = root  # type: ignore[attr-defined]
    srv.job_manager = JobManager(root, max_workers=2)  # type: ignore[attr-defined]
    return srv


def run_bridge_server(
    host: str = "127.0.0.1",
    port: int = 18765,
    *,
    base_out_dir: str | Path | None = None,
) -> None:
    srv = create_bridge_server(host, port, base_out_dir=base_out_dir)
    try:
        srv.serve_forever()
    finally:
        jm = getattr(srv, "job_manager", None)
        if jm is not None:
            jm.shutdown()
        srv.server_close()
