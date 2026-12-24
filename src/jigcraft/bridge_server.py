"""面向 嘉立创EDA专业版 `.eext` 伴侣插件的本地 HTTP 环回桥接服务 (`127.0.0.1`)。"""

from __future__ import annotations

import base64
import json
import re
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from jigcraft.cad.form_shell import FormShellParams, generate_form_enclosure
from jigcraft.eda.dut_audit import audit_dut
from jigcraft.eda.extractor import extract_from_snapshot_json


def _snapshot_to_dut(snapshot: dict[str, Any]):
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


class _BridgeHandler(BaseHTTPRequestHandler):
    server_version = "JigCraftBridge/0.3.0"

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

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, j-trace-id, *")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"ok": True, "service": "eprj3-jigcraft", "version": "0.3.0"})
            return
        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})

    def do_POST(self) -> None:
        try:
            raw = self._read_request_body()
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"invalid JSON body: {exc}"})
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
                    "error_count": report.error_count,
                    "warning_count": report.warning_count,
                    "highlight_designators": highlight_designators,
                    "issues": [f.model_dump() for f in report.findings],
                },
            )
            return

        if self.path == "/api/gen-form":
            out_dir = Path(
                data.get("output_dir") or (Path.cwd() / "jigcraft_bridge_out" / _safe_stem(dut.project_name))
            )
            params = FormShellParams(
                style=str(data.get("style", "robot")).lower(),  # type: ignore[arg-type]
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
            preview_b64 = ""
            if res.preview_png and Path(res.preview_png).exists():
                preview_b64 = base64.b64encode(Path(res.preview_png).read_bytes()).decode("ascii")
            draft_b64 = ""
            if res.draft_heatmap_png and Path(res.draft_heatmap_png).exists():
                draft_b64 = base64.b64encode(Path(res.draft_heatmap_png).read_bytes()).decode("ascii")
            self._send_json(
                200,
                {
                    "ok": res.ok,
                    "project_name": dut.project_name,
                    "output_dir": str(out_dir.resolve()),
                    "preview_png": res.preview_png,
                    "preview_png_b64": preview_b64,
                    "draft_heatmap_png": res.draft_heatmap_png,
                    "draft_heatmap_b64": draft_b64,
                    "draft_report": res.draft_report,
                    "assembly_step": res.assembly_step,
                    "interference_mm3": res.total_interference_volume_mm3,
                    "warnings": res.warnings,
                    "dfam_orientations": res.dfam_orientations,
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
