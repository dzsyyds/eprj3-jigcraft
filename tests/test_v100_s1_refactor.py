"""V1-S1 止血重构验收测试：版本 SSOT、模块化拆分、静态资源路由、端口 CORS 与 .eext 契约。"""

from __future__ import annotations

import json
import threading
import urllib.request
import zipfile
from pathlib import Path

from jigcraft import __version__
from jigcraft.bridge_server import (
    API_VERSION,
    BRIDGE_VERSION,
    MIN_EXTENSION_VERSION,
    _OBJ3D_MAX_ITEMS,
    _validate_origin,
    create_bridge_server,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_version_ssot_and_modular_sizes() -> None:
    assert BRIDGE_VERSION == __version__
    assert API_VERSION == 2
    assert MIN_EXTENSION_VERSION == "0.7.1"
    assert _OBJ3D_MAX_ITEMS == 8

    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version"]' in pyproject
    assert 'attr = "jigcraft.__version__"' in pyproject

    ext_manifest = json.loads((REPO_ROOT / "eda-extension" / "extension.json").read_text(encoding="utf-8"))
    assert ext_manifest["version"] == __version__
    assert ext_manifest["images"] == {"logo": "./images/logo.png"}
    assert "banner" not in ext_manifest["images"]

    index_ts = (REPO_ROOT / "eda-extension" / "src" / "index.ts").read_text(encoding="utf-8")
    assert "extensionConfig.version" in index_ts

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert f"v{__version__}" in readme
    assert "14-Tool MCP Server" in readme

    # Modular size gates (source template stays small; compiled iframe/panel.html inlines CSS/JS for 嘉立创EDA openIFrame)
    panel_tpl = (REPO_ROOT / "eda-extension" / "src" / "panel" / "template.html").read_text(encoding="utf-8")
    bridge_py = (REPO_ROOT / "src" / "jigcraft" / "bridge_server.py").read_text(encoding="utf-8")
    assert len(panel_tpl.splitlines()) < 1200
    assert len(bridge_py.splitlines()) < 450

    panel_html = (REPO_ROOT / "eda-extension" / "iframe" / "panel.html").read_text(encoding="utf-8")
    assert '<style id="jigcraft-style">' in panel_html
    assert '<script id="jigcraft-app">' in panel_html
    assert 'href="./panel.css"' not in panel_html
    assert 'src="./panel.bundle.js"' not in panel_html


def test_dynamic_localhost_origin_and_panel_asset_routes(tmp_path: Path) -> None:
    assert _validate_origin("http://127.0.0.1:19876") == (True, "http://127.0.0.1:19876")
    assert _validate_origin("http://localhost:28888") == (True, "http://localhost:28888")
    assert _validate_origin("http://evil.example:18765")[0] is False

    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        for route, mime_sub in (
            ("/panel.css", "text/css"),
            ("/ui/panel.css", "text/css"),
            ("/panel.bundle.js", "javascript"),
            ("/ui/panel.bundle.js", "javascript"),
        ):
            with urllib.request.urlopen(f"{base}{route}", timeout=5) as resp:
                assert resp.status == 200
                assert mime_sub in (resp.headers.get("Content-Type") or "")
                assert len(resp.read()) > 1000
    finally:
        srv.shutdown()
        srv.job_manager.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_eext_bundle_contains_modular_panel_assets() -> None:
    eext = REPO_ROOT / "eda-extension" / "build" / "dist" / f"eprj3-jigcraft-companion_v{__version__}.eext"
    assert eext.exists(), f"missing built extension: {eext}"
    with zipfile.ZipFile(eext, "r") as zf:
        names = set(zf.namelist())
        for req in (
            "iframe/panel.html",
            "iframe/panel.css",
            "iframe/panel.bundle.js",
            "iframe/viewer3d.bundle.js",
            "dist/index.js",
            "extension.json",
        ):
            assert req in names, f"missing {req} inside .eext"
        packaged_html = zf.read("iframe/panel.html").decode("utf-8")
        assert '<style id="jigcraft-style">' in packaged_html
        assert '<script id="jigcraft-app">' in packaged_html
        assert 'href="./panel.css"' not in packaged_html
        assert 'src="./panel.bundle.js"' not in packaged_html
