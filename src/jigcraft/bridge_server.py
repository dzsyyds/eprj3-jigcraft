"""面向 嘉立创EDA专业版 `.eext` 伴侣插件的本地 HTTP 环回桥接服务 (`127.0.0.1`)。"""

from __future__ import annotations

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
    server_version = "JigCraftBridge/0.2.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/health":
            self._send_json(200, {"ok": True, "service": "eprj3-jigcraft", "version": "0.2.0"})
            return
        self._send_json(404, {"ok": False, "error": f"unknown endpoint: {self.path}"})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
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
            report = audit_dut(dut)
            self._send_json(
                200,
                {
                    "ok": report.passed,
                    "project_name": report.project_name,
                    "error_count": report.error_count,
                    "warning_count": report.warning_count,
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
            )
            res = generate_form_enclosure(dut, out_dir, params)
            self._send_json(
                200,
                {
                    "ok": res.ok,
                    "project_name": dut.project_name,
                    "output_dir": str(out_dir.resolve()),
                    "preview_png": res.preview_png,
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
