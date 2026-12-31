"""静态 UI 资源定位、快照转换、遥测与演示板构造。"""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from jigcraft.eda.extractor import extract_from_snapshot_json
from jigcraft.eda.height_catalog import apply_height_catalog
from jigcraft.ir.models import (
    BoardOutline,
    ComponentRecord,
    DutIR,
    MountingHole,
    PadRecord,
)

_ALLOWED_UI_ASSETS = frozenset({"panel.css", "panel.bundle.js", "viewer3d.bundle.js"})
_ARTIFACT_EXTS = {".stl", ".step", ".stp", ".epcb2", ".svg", ".png", ".dxf", ".json", ".py", ".html", ".3mf", ".csv", ".md", ".zip"}
_INTERNAL_ARTIFACT_NAMES = frozenset({"outer_master.stl", "pcb_colored.glb", "form_result.json", "draft_report.json"})


def _iframe_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "eda-extension" / "iframe"


def _resolve_ui_html_path() -> Path | None:
    override = os.environ.get("JIGCRAFT_UI_HTML", "").strip()
    if override:
        p = Path(override)
        return p if p.exists() and p.is_file() else None
    default_path = _iframe_dir() / "panel.html"
    return default_path if default_path.exists() and default_path.is_file() else None


def _resolve_viewer3d_js_path() -> Path | None:
    override = os.environ.get("JIGCRAFT_VIEWER3D_JS", "").strip()
    if override:
        p = Path(override)
        return p if p.exists() and p.is_file() else None
    default_path = _iframe_dir() / "viewer3d.bundle.js"
    return default_path if default_path.exists() and default_path.is_file() else None


def _resolve_ui_asset_path(filename: str) -> Path | None:
    if filename not in _ALLOWED_UI_ASSETS:
        return None
    if filename == "viewer3d.bundle.js":
        return _resolve_viewer3d_js_path()
    default_path = _iframe_dir() / filename
    return default_path if default_path.exists() and default_path.is_file() else None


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
    """构建开箱即用的单板演示 DutIR（委托给内置开源开发板预设库）。"""
    from jigcraft.eda.board_presets import build_board_preset

    return build_board_preset("demo_single")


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
    if s == ".dxf":
        return "dxf"
    if s in {".svg", ".png"}:
        return "preview"
    if s == ".html":
        return "report"
    if s == ".py":
        return "script"
    return "data"


def _artifact_sort_key(p: Path) -> tuple[int, str]:
    name = p.name.lower()
    if name == "print_plate.3mf":
        return (0, name)
    if p.suffix.lower() in {".step", ".stp", ".epcb2"}:
        return (1, name)
    if name in {"faceplate.dxf", "faceplate.svg"}:
        return (2, name)
    if name in {"bottom_shell.stl", "top_shell.stl"}:
        return (3, name)
    if p.suffix.lower() == ".svg":
        return (4, name)
    if name in {"mechanical_bom.md", "mechanical_bom.csv"}:
        return (5, name)
    return (6, name)


def _collect_artifact_files(out_dir: Path, limit: int = 24) -> list[dict[str, Any]]:
    if not out_dir.exists():
        return []
    candidates: list[Path] = []
    for p in out_dir.rglob("*"):
        if (
            p.is_file()
            and p.suffix.lower() in _ARTIFACT_EXTS
            and p.name.lower() not in _INTERNAL_ARTIFACT_NAMES
        ):
            candidates.append(p)
    candidates.sort(key=_artifact_sort_key)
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

