"""HTTP 安全守卫、版本握手与请求体约束常量。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from jigcraft import __version__ as BRIDGE_VERSION

API_VERSION = 2
MIN_EXTENSION_VERSION = "0.7.1"
_ENDPOINTS = [
    "/health",
    "/ui",
    "/ui/meta",
    "/ui/panel.css",
    "/ui/panel.bundle.js",
    "/ui/viewer3d.js",
    "/api/demo-board",
    "/api/demo-presets",
    "/api/print-profiles",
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
    "/api/wish/gallery",
    "/api/wish/grill",
    "/api/wish/patch",
    "/api/wish/generate",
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


class _HttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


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
