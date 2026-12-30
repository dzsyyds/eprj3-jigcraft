"""面向 嘉立创EDA专业版 `.eext` 伴侣插件的本地 HTTP 环回桥接服务 (`127.0.0.1`)。"""

from __future__ import annotations

import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from jigcraft.bridge.assets import (
    _build_demo_single_board,
    _collect_artifact_files,
    _dut_telemetry,
    _file_kind,
    _file_to_b64,
    _resolve_ui_asset_path,
    _resolve_ui_html_path,
    _resolve_viewer3d_js_path,
    _safe_stem,
    _snapshot_to_dut,
)
from jigcraft.bridge.executors import (
    _exec_ai_codegen,
    _exec_ai_shell,
    _exec_gen_form,
    _exec_plan_jig,
)
from jigcraft.bridge.http_security import (
    API_VERSION,
    BRIDGE_VERSION,
    MIN_EXTENSION_VERSION,
    _ALLOWED_HOSTS,
    _ALLOWED_REMOTE_ORIGINS,
    _ENDPOINTS,
    _MAX_BODY_BYTES,
    _MAX_CHUNK_HEADER_LINE,
    _MAX_DXF_BYTES,
    _MAX_TRAILER_LINES,
    _HttpError,
    _PayloadTooLargeError,
    _ext_version_upgrade_error,
    _extract_host_name,
    _parse_semver,
    _validate_origin,
)
from jigcraft.bridge.routes_get import handle_get
from jigcraft.bridge.routes_post import handle_post
from jigcraft.bridge.viewer_store import (
    _OBJ3D_CACHE,
    _OBJ3D_MAX_ITEMS,
    _VIEWER_BUNDLES,
    _VIEWER_LOCK,
    _VIEWER_MAX_BUNDLES,
    _export_dut_pcb_preview_stl,
    _obj3d_cache_key,
    _register_multiboard_viewer_bundle,
    _register_viewer_bundle,
    _resolve_snapshot_obj3d,
)
from jigcraft.cad.multiboard import MultiBoardShellParams
from jigcraft.ir.models import (
    AssemblyIR,
    BoardLayerSpec,
    BoardMateRule,
    BoardPose,
    ComponentOverride,
    DutIR,
)
from jigcraft.job_manager import JobManager

__all__ = [
    "API_VERSION",
    "BRIDGE_VERSION",
    "MIN_EXTENSION_VERSION",
    "_ENDPOINTS",
    "_OBJ3D_CACHE",
    "_OBJ3D_MAX_ITEMS",
    "_VIEWER_BUNDLES",
    "_VIEWER_LOCK",
    "_VIEWER_MAX_BUNDLES",
    "_BridgeHandler",
    "_build_demo_single_board",
    "_collect_artifact_files",
    "_dut_telemetry",
    "_exec_ai_codegen",
    "_exec_ai_shell",
    "_exec_gen_form",
    "_exec_plan_jig",
    "_ext_version_upgrade_error",
    "_register_multiboard_viewer_bundle",
    "_register_viewer_bundle",
    "_resolve_snapshot_obj3d",
    "_resolve_ui_asset_path",
    "_resolve_ui_html_path",
    "_resolve_viewer3d_js_path",
    "_snapshot_to_dut",
    "_validate_origin",
    "create_bridge_server",
    "run_bridge_server",
]


class _BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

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
                if len(line) > _MAX_CHUNK_HEADER_LINE:
                    raise ValueError("chunk size line too long")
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
                    raise _PayloadTooLargeError("请求体超过 48MB 限制")
                chunk = self.rfile.read(size)
                if len(chunk) < size:
                    raise ValueError("incomplete chunk payload")
                chunks.append(chunk)
                crlf = self.rfile.readline(4)
                if crlf not in (b"\r\n", b"\n", b""):
                    raise ValueError("malformed chunk terminator")
            return b"".join(chunks)
        raw_len = self.headers.get("Content-Length") or "0"
        length = int(raw_len)
        if length < 0:
            raise ValueError("negative Content-Length")
        if length > _MAX_BODY_BYTES:
            raise _PayloadTooLargeError("请求体超过 48MB 限制")
        return self.rfile.read(length) if length > 0 else b""

    def _cors_headers_for_request(self) -> dict[str, str]:
        ok, allow_origin = _validate_origin(self.headers.get("Origin"))
        if ok and allow_origin:
            return {"Access-Control-Allow-Origin": allow_origin, "Vary": "Origin"}
        return {}

    def _guard_host_and_origin(self) -> bool:
        host_name = _extract_host_name(self.headers.get("Host") or "")
        if host_name and host_name not in _ALLOWED_HOSTS:
            self._send_json(403, {"ok": False, "error": "forbidden Host header"})
            return False
        origin_ok, _ = _validate_origin(self.headers.get("Origin"))
        if not origin_ok:
            self._send_json(403, {"ok": False, "error": "forbidden Origin header"})
            return False
        return True

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        for k, v in self._cors_headers_for_request().items():
            self.send_header(k, v)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-JigCraft-Ext-Version")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(
        self,
        status: int,
        raw: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        for k, v in self._cors_headers_for_request().items():
            self.send_header(k, v)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-JigCraft-Ext-Version")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _resolve_out_dir(self, data: dict[str, Any], dut: DutIR, subdir: str) -> Path:
        base_root = Path(
            getattr(self.server, "base_out_dir", None) or (Path.cwd() / "jigcraft_bridge_out")
        ).resolve()
        raw_out = data.get("output_dir")
        if raw_out:
            candidate = Path(str(raw_out)).expanduser()
            resolved = candidate.resolve() if candidate.is_absolute() else (base_root / candidate).resolve()
            if resolved != base_root and not resolved.is_relative_to(base_root):
                raise _HttpError(400, "output_dir escapes bridge base output directory")
            out_dir = resolved
        else:
            out_dir = (base_root / _safe_stem(dut.project_name) / subdir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    def do_OPTIONS(self) -> None:
        if not self._guard_host_and_origin():
            return
        self.send_response(204)
        for k, v in self._cors_headers_for_request().items():
            self.send_header(k, v)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-JigCraft-Ext-Version")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _base_out_root(self) -> Path:
        root = Path(
            getattr(self.server, "base_out_dir", None) or (Path.cwd() / "jigcraft_bridge_out")
        ).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _extract_assembly_obj3d_map(self, data: Any, assembly: AssemblyIR) -> dict[str, tuple[str | None, str | None]]:
        out: dict[str, tuple[str | None, str | None]] = {}
        raw_boards = data.get("boards") if isinstance(data, dict) else None
        if not isinstance(raw_boards, list):
            return out
        for idx, b in enumerate(raw_boards):
            if idx >= len(assembly.boards) or not isinstance(b, dict):
                continue
            snap = b.get("snapshot")
            if isinstance(snap, dict):
                obj_t, obj_z = _resolve_snapshot_obj3d(snap, assembly.boards[idx].dut)
                if obj_t or obj_z:
                    out[assembly.boards[idx].board_id] = (obj_t, obj_z)
        return out

    def _parse_assembly_payload(self, data: Any) -> AssemblyIR:
        if not isinstance(data, dict):
            raise _HttpError(400, "invalid multiboard payload")
        raw_boards = data.get("boards")
        if not isinstance(raw_boards, list) or len(raw_boards) < 2:
            raise _HttpError(400, "至少需要 2 块板卡才能进行多板叠层")
        boards: list[BoardLayerSpec] = []
        for idx, item in enumerate(raw_boards):
            if not isinstance(item, dict):
                raise _HttpError(400, f"boards[{idx}] 必须为对象")
            snap = item.get("snapshot")
            dut_obj = _snapshot_to_dut(snap) if isinstance(snap, dict) else None
            if dut_obj is None:
                raw_dut = item.get("dut_ir")
                if not isinstance(raw_dut, dict):
                    raise _HttpError(400, f"boards[{idx}] 缺少 snapshot 或 dut_ir")
                dut_obj = DutIR.model_validate(raw_dut)
            pose_raw = item.get("pose") if isinstance(item.get("pose"), dict) else {}
            boards.append(
                BoardLayerSpec(
                    board_id=str(item.get("board_id") or f"b{idx + 1}"),
                    name=str(item.get("name") or dut_obj.project_name or f"Board_{idx + 1}"),
                    role=str(item.get("role") or ("base" if idx == 0 else "daughter")),
                    dut=dut_obj,
                    pose=BoardPose.model_validate(pose_raw),
                )
            )
        mates_raw = data.get("mates") if isinstance(data.get("mates"), list) else []
        mates = [BoardMateRule.model_validate(m) for m in mates_raw if isinstance(m, dict)]
        return AssemblyIR(
            assembly_name=str(data.get("assembly_name") or "multiboard_assembly"),
            mode=str(data.get("mode") or "sandwich"),  # type: ignore[arg-type]
            boards=boards,
            mates=mates,
            min_clearance_mm=float(data.get("min_clearance_mm") if data.get("min_clearance_mm") is not None else 0.8),
        )

    def _get_job_manager(self) -> JobManager:
        jm = getattr(self.server, "job_manager", None)
        if jm is None:
            jm = JobManager(self._base_out_root(), max_workers=2)
            self.server.job_manager = jm  # type: ignore[attr-defined]
        return jm

    def _overrides_file(self, project_key: str) -> Path:
        root = self._base_out_root() / "_overrides"
        root.mkdir(parents=True, exist_ok=True)
        return root / f"{_safe_stem(project_key)}.json"

    def _load_overrides(self, project_key: str) -> list[dict[str, Any]]:
        fp = self._overrides_file(project_key)
        if not fp.exists():
            return []
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except Exception:
            return []

    def _save_overrides(self, project_key: str, overrides: list[dict[str, Any]]) -> list[dict[str, Any]]:
        validated = [ComponentOverride.model_validate(item).model_dump() for item in overrides]
        fp = self._overrides_file(project_key)
        fp.write_text(json.dumps(validated, ensure_ascii=False, indent=2), encoding="utf-8")
        return validated

    def _check_version_gate(self, path_only: str) -> bool:
        if path_only.startswith("/api/"):
            err = _ext_version_upgrade_error(self.headers.get("X-JigCraft-Ext-Version"))
            if err is not None:
                self._send_json(426, err)
                return False
        return True

    def do_GET(self) -> None:
        handle_get(self)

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
            raw = self._read_request_body()
            data = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(data, dict):
                self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
                return
            handle_post(self, data)
        except _PayloadTooLargeError as exc:
            self._send_json(413, {"ok": False, "error": str(exc)})
        except _HttpError as exc:
            self._send_json(exc.status, {"ok": False, "error": exc.message})
        except (ValidationError, ValueError, TypeError) as exc:
            self._send_json(400, {"ok": False, "error": f"invalid parameters: {exc}"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": f"internal server error: {exc}"})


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
