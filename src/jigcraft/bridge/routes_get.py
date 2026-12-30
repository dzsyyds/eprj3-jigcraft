"""桥接服务 GET 路由处理器。"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from jigcraft.bridge.assets import (
    _build_demo_single_board,
    _dut_telemetry,
    _resolve_ui_asset_path,
    _resolve_ui_html_path,
    _resolve_viewer3d_js_path,
)
from jigcraft.bridge.http_security import (
    API_VERSION,
    BRIDGE_VERSION,
    MIN_EXTENSION_VERSION,
    _ENDPOINTS,
)
from jigcraft.bridge.viewer_store import _VIEWER_BUNDLES, _VIEWER_LOCK
from jigcraft.cad.multiboard import build_demo_multiboard_payload
from jigcraft.cad.print_profile import list_print_profiles
from jigcraft.eda.board_presets import build_board_preset, list_board_presets
from jigcraft.eda.height_catalog import get_height_catalog_path, load_height_catalog


def handle_get(handler: Any) -> None:
    if not handler._guard_host_and_origin():
        return
    parsed_url = urlparse(handler.path)
    path_only = parsed_url.path
    if not handler._check_version_gate(path_only):
        return
    if path_only == "/health":
        handler._send_json(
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
            handler._send_json(404, {"ok": False, "error": "panel.html not found"})
            return
        raw = ui_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()[:16]
        handler._send_json(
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
        handler._send_json(
            200,
            {"ok": True, "project": project_key, "overrides": handler._load_overrides(project_key) if project_key else []},
        )
        return
    if path_only == "/api/height-catalog":
        cat = load_height_catalog()
        handler._send_json(
            200,
            {
                "ok": True,
                "path": str(get_height_catalog_path()),
                **cat,
            },
        )
        return
    if path_only == "/api/demo-presets":
        handler._send_json(200, {"ok": True, "presets": list_board_presets()})
        return
    if path_only == "/api/print-profiles":
        handler._send_json(200, {"ok": True, "profiles": list_print_profiles()})
        return
    if path_only == "/api/demo-board":
        qs = parse_qs(parsed_url.query)
        preset_id = (qs.get("preset") or ["demo_single"])[0].strip() or "demo_single"
        try:
            demo_dut = build_board_preset(preset_id)
        except ValueError as exc:
            handler._send_json(400, {"ok": False, "error": str(exc)})
            return
        handler._send_json(
            200,
            {
                "ok": True,
                "preset": preset_id,
                "dut_ir": demo_dut.model_dump(),
                "board": _dut_telemetry(demo_dut),
            },
        )
        return
    if path_only == "/api/multiboard/demo":
        handler._send_json(200, {"ok": True, **build_demo_multiboard_payload()})
        return
    if path_only == "/api/jobs":
        jm = handler._get_job_manager()
        handler._send_json(200, {"ok": True, "jobs": jm.list_jobs()})
        return
    if path_only.startswith("/api/jobs/"):
        rest = path_only[len("/api/jobs/") :].strip("/")
        parts = rest.split("/")
        job_id = parts[0] if parts else ""
        if not re.match(r"^[A-Za-z0-9_-]{4,64}$", job_id):
            handler._send_json(400, {"ok": False, "error": "invalid job_id"})
            return
        jm = handler._get_job_manager()
        if len(parts) == 1:
            job = jm.get_job(job_id, include_result=True)
            if job is None:
                handler._send_json(404, {"ok": False, "error": "job not found"})
                return
            handler._send_json(200, {"ok": True, "job": job})
            return
        if len(parts) == 2 and parts[1] == "thumb":
            thumb = jm.get_thumbnail_path(job_id)
            if thumb is None:
                handler._send_json(404, {"ok": False, "error": "thumbnail not found"})
                return
            handler._send_bytes(200, thumb.read_bytes(), "image/png", extra_headers={"Cache-Control": "no-store"})
            return
        if len(parts) == 2 and parts[1] == "events":
            sub_q = jm.subscribe(job_id)
            if sub_q is None:
                handler._send_json(404, {"ok": False, "error": "job not found"})
                return
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "no-cache")
            handler.send_header("Connection", "close")
            for k, v in handler._cors_headers_for_request().items():
                handler.send_header(k, v)
            handler.end_headers()
            try:
                import queue as _q

                while True:
                    try:
                        pkt = sub_q.get(timeout=10.0)
                    except _q.Empty:
                        handler.wfile.write(b": keepalive\n\n")
                        handler.wfile.flush()
                        continue
                    if pkt is None:
                        break
                    ev_name = str(pkt.get("event") or "progress")
                    payload = json.dumps(pkt.get("data") or {}, ensure_ascii=False)
                    handler.wfile.write(f"event: {ev_name}\ndata: {payload}\n\n".encode("utf-8"))
                    handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                jm.unsubscribe(job_id, sub_q)
            return
    if path_only == "/ui":
        ui_path = _resolve_ui_html_path()
        if ui_path is None:
            handler._send_json(404, {"ok": False, "error": "panel.html not found"})
            return
        raw = ui_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()[:16]
        handler._send_bytes(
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
    if path_only in {"/ui/panel.css", "/panel.css"}:
        css_path = _resolve_ui_asset_path("panel.css")
        if css_path is None:
            handler._send_json(404, {"ok": False, "error": "panel.css not found"})
            return
        handler._send_bytes(
            200,
            css_path.read_bytes(),
            "text/css; charset=utf-8",
            extra_headers={"Cache-Control": "no-store"},
        )
        return
    if path_only in {"/ui/panel.bundle.js", "/panel.bundle.js"}:
        js_path = _resolve_ui_asset_path("panel.bundle.js")
        if js_path is None:
            handler._send_json(404, {"ok": False, "error": "panel.bundle.js not found"})
            return
        handler._send_bytes(
            200,
            js_path.read_bytes(),
            "application/javascript; charset=utf-8",
            extra_headers={"Cache-Control": "no-store"},
        )
        return
    if path_only in {"/ui/viewer3d.js", "/viewer3d.bundle.js"}:
        js_path = _resolve_viewer3d_js_path()
        if js_path is None:
            handler._send_json(404, {"ok": False, "error": "viewer3d.bundle.js not found"})
            return
        raw = js_path.read_bytes()
        handler._send_bytes(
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
            handler._send_json(404, {"ok": False, "error": "mesh token or part not found"})
            return
        with _VIEWER_LOCK:
            bundle = _VIEWER_BUNDLES.get(token)
            target = bundle.get(part) if bundle else None
        if target is None or not target.exists() or not target.is_file():
            handler._send_json(404, {"ok": False, "error": "mesh token or part not found"})
            return
        raw = target.read_bytes()
        fmt = "glb" if target.suffix.lower() == ".glb" else "stl"
        if encoding == "base64":
            handler._send_json(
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
            handler._send_bytes(
                200,
                raw,
                mime,
                extra_headers={"Cache-Control": "no-store"},
            )
        return
    handler._send_json(404, {"ok": False, "error": f"unknown endpoint: {handler.path}"})
