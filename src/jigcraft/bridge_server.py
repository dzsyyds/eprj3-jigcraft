"""面向 嘉立创EDA专业版 `.eext` 伴侣插件的本地 HTTP 环回桥接服务 (`127.0.0.1`)。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from jigcraft.ai.mesh_providers import MeshGenerationRequest, run_ai_prompt_to_enclosure
from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.custom_recipe import CustomShellRecipe, parse_prompt_to_recipe
from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.cad.interference import check_interference
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.extractor import extract_from_snapshot_json
from jigcraft.eda.lceda_client import LcedaCliError
from jigcraft.eda.native_shell import export_native_shell_epcb2
from jigcraft.ir.models import DutIR
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script
from jigcraft.solver.dft_planner import plan_probes
from jigcraft.solver.panel_dft import build_panel_dft_bundle
from jigcraft.solver.svg_overlay import render_overlay_svg

BRIDGE_VERSION = "0.5.0"
_ENDPOINTS = [
    "/health",
    "/ui",
    "/ui/meta",
    "/api/inspect",
    "/api/audit",
    "/api/plan-jig",
    "/api/panel-dft",
    "/api/parse-recipe",
    "/api/gen-form",
    "/api/gen-shell",
    "/api/ai-shell",
]


def _resolve_ui_html_path() -> Path | None:
    override = os.environ.get("JIGCRAFT_UI_HTML", "").strip()
    if override:
        p = Path(override)
        return p if p.exists() and p.is_file() else None
    default_path = Path(__file__).resolve().parents[2] / "eda-extension" / "iframe" / "panel.html"
    return default_path if default_path.exists() and default_path.is_file() else None
_ALLOWED_MESH_EXTS = {".glb", ".gltf", ".stl", ".obj", ".3mf"}
_ALLOWED_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
_ARTIFACT_EXTS = {".stl", ".step", ".stp", ".epcb2", ".svg", ".png", ".json", ".py", ".html", ".3mf"}


def _snapshot_to_dut(snapshot: dict[str, Any]) -> DutIR:
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf:
        json.dump(snapshot, tf, ensure_ascii=False)
        tmp_path = Path(tf.name)
    try:
        return extract_from_snapshot_json(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _safe_stem(name: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", name).strip("_")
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
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                size_str = line.split(b";", 1)[0].strip()
                if not size_str:
                    continue
                size = int(size_str, 16)
                if size == 0:
                    while True:
                        trailer = self.rfile.readline()
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        cl = self.headers.get("Content-Length")
        if cl is not None:
            length = int(cl or "0")
            return self.rfile.read(length) if length > 0 else b"{}"
        return b"{}"

    def _send_json(self, code: int, payload: dict[str, Any], extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self, code: int, body: bytes, content_type: str, extra_headers: dict[str, str] | None = None
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _resolve_out_dir(self, data: dict[str, Any], dut: DutIR, subdir: str) -> Path:
        raw_out = data.get("output_dir")
        if raw_out:
            p = Path(str(raw_out))
        else:
            p = Path.cwd() / "jigcraft_bridge_out" / _safe_stem(dut.project_name) / subdir
        p.mkdir(parents=True, exist_ok=True)
        return p

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, j-trace-id, *")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_GET(self) -> None:
        path_only = self.path.split("?", 1)[0]
        if path_only == "/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "eprj3-jigcraft",
                    "version": BRIDGE_VERSION,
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
                {"ok": True, "version": BRIDGE_VERSION, "sha256": digest, "bytes": len(raw)},
                extra_headers={"Cache-Control": "no-store"},
            )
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
        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})

    def do_POST(self) -> None:
        try:
            raw = self._read_request_body()
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid JSON body: {exc}"})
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
                    "board": board,
                    "error_count": report.error_count,
                    "warning_count": report.warning_count,
                    "highlight_designators": highlight_designators,
                    "issues": [f.model_dump() for f in report.findings],
                },
            )
            return

        if self.path == "/api/plan-jig":
            out_dir = self._resolve_out_dir(data, dut, "dft_jig")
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
            try:
                probe_plan = plan_probes(
                    dut,
                    target_nets=net_list,
                    probe_type=probe_type,  # type: ignore[arg-type]
                    allow_vias=allow_vias,
                    allow_downgrade=allow_downgrade,
                )
                (out_dir / "dut_ir.json").write_text(dut.model_dump_json(indent=2), encoding="utf-8")
                (out_dir / "probe_plan.json").write_text(probe_plan.model_dump_json(indent=2), encoding="utf-8")
                svg_path = out_dir / "overlay_verify.svg"
                render_overlay_svg(dut, probe_plan, svg_path)

                cad_res = None
                intf_res = None
                preview_png_path: Path | None = None
                interference_mm3: float | None = None
                if gen_3d:
                    cad_dir = out_dir / "cad_out"
                    params = JigParams(enclosure_mode=enclosure_mode)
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

                if build_report:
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
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"plan-jig failed: {exc}"})
                return

            self._send_json(
                200,
                {
                    "ok": bool(probe_plan.ok and (intf_res.ok if intf_res is not None else True)),
                    "project_name": dut.project_name,
                    "board": board,
                    "output_dir": str(out_dir.resolve()),
                    "probe_count": len(probe_plan.probes),
                    "target_net_count": len(probe_plan.target_nets),
                    "coverage_ratio": round(float(probe_plan.coverage_ratio), 4),
                    "alignment_strategy": probe_plan.alignment_strategy,
                    "issues": [iss.model_dump() for iss in probe_plan.issues],
                    "overlay_svg_b64": _file_to_b64(svg_path),
                    "preview_png_b64": _file_to_b64(preview_png_path),
                    "interference_mm3": interference_mm3,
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
            custom_recipe_obj = None
            raw_recipe = data.get("custom_recipe")
            if isinstance(raw_recipe, dict):
                try:
                    custom_recipe_obj = CustomShellRecipe.model_validate(raw_recipe)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"invalid custom_recipe: {exc}"})
                    return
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
            )
            try:
                res = generate_form_enclosure(dut, out_dir, params)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"form generation failed: {exc}"})
                return
            self._send_json(
                200,
                {
                    "ok": res.ok,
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
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        if self.path == "/api/gen-shell":
            out_dir = self._resolve_out_dir(data, dut, "native_shell")
            shell_type = "DRAWER" if str(data.get("shell_type", "T&B")).upper() == "DRAWER" else "T&B"
            raw_margin = data.get("margin_mm")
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
            provider = str(data.get("provider", "replay")).lower()
            mesh_path_raw = data.get("mesh_path")
            mesh_path_final = str(mesh_path_raw).strip() if mesh_path_raw else None
            image_path_final: str | None = None

            mesh_b64 = data.get("mesh_file_b64")
            if mesh_b64:
                raw_name = str(data.get("mesh_filename") or "uploaded.glb")
                suffix = Path(raw_name).suffix.lower()
                if suffix not in _ALLOWED_MESH_EXTS:
                    self._send_json(400, {"ok": False, "error": f"unsupported mesh extension: {suffix}"})
                    return
                try:
                    raw_bytes = base64.b64decode(str(mesh_b64), validate=False)
                except Exception as exc:
                    self._send_json(400, {"ok": False, "error": f"invalid mesh base64: {exc}"})
                    return
                if len(raw_bytes) > _MAX_UPLOAD_BYTES:
                    self._send_json(413, {"ok": False, "error": "mesh file exceeds 30MB limit"})
                    return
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

            raw_scale = data.get("scale")
            scale_val = float(raw_scale) if raw_scale not in (None, "", 0, "0") else None
            endpoint_raw = data.get("endpoint_url")
            req = MeshGenerationRequest(
                provider=provider,  # type: ignore[arg-type]
                prompt=str(data.get("prompt") or "极简圆润桌面小机器人外壳，带双耳装饰与正面凹槽"),
                image_path=image_path_final,
                mesh_path=mesh_path_final,
                endpoint_url=str(endpoint_raw).strip() if endpoint_raw else None,
                up_axis="z" if str(data.get("up_axis", "y")).lower() == "z" else "y",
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
            try:
                res = run_ai_prompt_to_enclosure(dut, out_dir, req, params)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"ai-shell failed: {exc}"})
                return
            mg = res.mesh_generation
            fr = res.form_result
            self._send_json(
                200,
                {
                    "ok": fr.ok,
                    "project_name": dut.project_name,
                    "board": board,
                    "provider": mg.provider,
                    "raw_watertight": mg.watertight_raw,
                    "faces_raw": mg.faces_raw,
                    "vertices_raw": mg.vertices_raw,
                    "interference_mm3": fr.total_interference_volume_mm3,
                    "preview_png_b64": _file_to_b64(fr.preview_png),
                    "draft_heatmap_b64": _file_to_b64(fr.draft_heatmap_png),
                    "draft_report": fr.draft_report,
                    "assembly_step": fr.assembly_step,
                    "output_dir": str(out_dir.resolve()),
                    "warnings": fr.warnings,
                    "files": _collect_artifact_files(out_dir),
                },
            )
            return

        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})


def create_bridge_server(host: str = "127.0.0.1", port: int = 18765) -> ThreadingHTTPServer:
    """创建仅绑定本地环回地址的轻量 HTTP 桥接服务。"""
    return ThreadingHTTPServer((host, port), _BridgeHandler)


def run_bridge_server(host: str = "127.0.0.1", port: int = 18765) -> None:
    srv = create_bridge_server(host, port)
    try:
        srv.serve_forever()
    finally:
        srv.server_close()
