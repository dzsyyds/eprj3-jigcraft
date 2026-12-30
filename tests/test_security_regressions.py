"""Security regression tests covering SA-01 through SA-06."""

from __future__ import annotations

import ast
import inspect
import io
import json
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from jigcraft import mcp_server
from jigcraft.bridge_server import _safe_stem, create_bridge_server
from jigcraft.cad.builder_b123d import JigParams, export_cad_outputs
from jigcraft.cad.code_sandbox import _sanitized_env, run_sandbox_script
from jigcraft.cad.sandbox_worker import (
    SandboxSecurityError,
    _build_restricted_globals,
    validate_sandbox_ast,
)
from jigcraft.cad.sw_export import export_solidworks_bundle
from jigcraft.eda.carrier_pcb import _GEN_CARRIER_PCB_JS, prepare_carrier_pcb_args
from jigcraft.eda.dxf_sync import _LIVE_SYNC_CLONE_JS, prepare_dxf_clone_args
from jigcraft.eda.extractor import extract_from_eprj3
from jigcraft.eda.lceda_client import LcedaCliError, detect_eda_cli
from jigcraft.ir.models import DutIR, ProbePlan
from jigcraft.net_guard import _SafeRedirectHandler, read_bounded, validate_http_url
from jigcraft.report.html_report import generate_html_report
from jigcraft.report.test_script_gen import export_pinout_json, generate_test_script

REPO_ROOT = Path(__file__).resolve().parents[1]
TC01_DIR = REPO_ROOT / "examples" / "tc01_555_breathing_led"
TC02_IR = REPO_ROOT / "examples" / "tc02_esp32_sensor_node" / "dut_ir.json"


def _sample_snapshot() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "projectName": "SecTestBoard",
        "outlines": [[0, 0, 1600, 0, 1600, 1200, 0, 1200]],
        "components": [
            {
                "primitiveId": "c1",
                "designator": "U1",
                "name": "MCU",
                "footprint": "SOIC-8",
                "layer": 1,
                "x": 800,
                "y": 600,
                "rotation": 0,
            }
        ],
        "pads": [
            {
                "primitiveId": "p1",
                "componentId": "c1",
                "designator": "U1",
                "padNumber": "1",
                "net": "VCC",
                "layer": 2,
                "x": 750,
                "y": 600,
                "rotation": 0,
                "pad": ["RECT", 40, 40],
                "hole": None,
                "metallization": True,
                "padType": 1,
            }
        ],
        "vias": [],
    }


def _raw_http(port: int, raw_req: bytes) -> tuple[str, str]:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(raw_req)
        chunks: list[bytes] = []
        while True:
            buf = sock.recv(4096)
            if not buf:
                break
            chunks.append(buf)
    raw = b"".join(chunks).decode("utf-8", errors="replace")
    head, _, body = raw.partition("\r\n\r\n")
    return head, body


# ---------------------------------------------------------------------------
# SA-01: build123d AST & Runtime Sandbox Escape Remediation
# ---------------------------------------------------------------------------

def test_sa01_sandbox_blocks_submodule_io_and_private_escapes(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json(TC02_IR.read_text(encoding="utf-8"))
    escape_payloads = [
        "bd.importers.os.system('echo pwn')\n",
        "from build123d.importers import os as m\nm.system('echo pwn')\n",
        "from build123d import export_step\n",
        "from build123d import *\n",
        "bd.export_step(None, 'pwn.step')\n",
        "x = '{0.__class__}'.format(dut)\n",
        "x = dut._data\n",
        "x = bd._members\n",
    ]
    for code in escape_payloads:
        viols = validate_sandbox_ast(code)
        assert viols, f"Expected AST rejection for: {code!r}"
        res = run_sandbox_script(dut, code, tmp_path / "sa01_case", timeout_sec=10.0)
        assert res.ok is False
        assert res.stage_failed == "ast_security"

    # Runtime proxy & safe __import__ defense-in-depth
    env = _build_restricted_globals({"width_mm": 40.0})
    bd_proxy = env["bd"]
    for forbidden in ("importers", "exporters", "mesher", "text", "export_step", "import_step", "_members"):
        with pytest.raises(AttributeError):
            getattr(bd_proxy, forbidden)
    with pytest.raises(TypeError):
        bd_proxy.Box = None  # type: ignore[misc]

    safe_imp = env["__builtins__"]["__import__"]
    with pytest.raises(SandboxSecurityError):
        safe_imp("build123d.importers")
    with pytest.raises(SandboxSecurityError):
        safe_imp("build123d", fromlist=("export_step",))
    with pytest.raises(SandboxSecurityError):
        safe_imp("build123d", fromlist=("*",))

    # Environment isolation check
    iso_tmp = tmp_path / "iso_tmp"
    sanitized = _sanitized_env(iso_tmp)
    for stripped in ("LOCALAPPDATA", "APPDATA", "COMSPEC"):
        assert stripped not in sanitized
    assert sanitized["PYTHONNOUSERSITE"] == "1"
    assert sanitized["PYTHONDONTWRITEBYTECODE"] == "1"
    assert sanitized["HOME"] == str(iso_tmp.resolve())
    assert sanitized["USERPROFILE"] == str(iso_tmp.resolve())


# ---------------------------------------------------------------------------
# SA-02 & SA-06 (Bridge): Host/Origin/CORS/Content-Type/Path/SSRF/Body caps
# ---------------------------------------------------------------------------

def test_sa02_sa06_bridge_hardening(tmp_path: Path) -> None:
    assert ".." not in _safe_stem("..//../../etc")
    assert "." not in _safe_stem("a..b.c")

    srv = create_bridge_server("127.0.0.1", 0, base_out_dir=tmp_path)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # Bad Host (DNS rebinding)
        head, _ = _raw_http(port, b"GET /health HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
        assert "403" in head
        assert "Access-Control-Allow-Origin" not in head

        # Bad Origin
        head, _ = _raw_http(
            port,
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: https://evil.example\r\nConnection: close\r\n\r\n".encode(),
        )
        assert "403" in head
        assert "Access-Control-Allow-Origin" not in head

        # Origin: null
        head, _ = _raw_http(
            port,
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: null\r\nConnection: close\r\n\r\n".encode(),
        )
        assert "403" in head

        # Allowed loopback Origin reflects exact Origin + Vary: Origin (never *)
        head, _ = _raw_http(
            port,
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:5173\r\nConnection: close\r\n\r\n".encode(),
        )
        assert "200 OK" in head
        assert "Access-Control-Allow-Origin: http://127.0.0.1:5173" in head
        assert "Vary: Origin" in head
        assert "Access-Control-Allow-Origin: *" not in head

        # Non-JSON Content-Type rejected (415)
        head, _ = _raw_http(
            port,
            f"POST /api/inspect HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: text/plain\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{{}}".encode(),
        )
        assert "415" in head

        # Negative Content-Length rejected (400)
        head, _ = _raw_http(
            port,
            f"POST /api/inspect HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: -5\r\nConnection: close\r\n\r\n".encode(),
        )
        assert "400" in head

        # Oversized Content-Length rejected (413)
        head, _ = _raw_http(
            port,
            f"POST /api/inspect HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nContent-Length: 999999999\r\nConnection: close\r\n\r\n".encode(),
        )
        assert "413" in head

        def _post_json(path: str, payload: dict) -> tuple[int, dict]:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        snap = _sample_snapshot()

        # output_dir escape rejected (400)
        escape_dir = tmp_path.parent / "jigcraft_escape_test"
        st, body = _post_json("/api/plan-jig", {"snapshot": snap, "output_dir": str(escape_dir)})
        assert st == 400 and "escapes" in body["error"]
        assert not escape_dir.exists()

        # Server-side mesh_path rejected (400)
        st, body = _post_json(
            "/api/ai-shell",
            {"snapshot": snap, "provider": "file", "mesh_path": "C:/Windows/win.ini"},
        )
        assert st == 400 and "mesh_path" in body["error"]

        # SSRF URLs rejected (400)
        for bad_url in ("file:///C:/Windows/win.ini", "http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:9999/gen"):
            st, body = _post_json(
                "/api/ai-shell",
                {"snapshot": snap, "provider": "hunyuan_http", "endpoint_url": bad_url},
            )
            assert st == 400, f"Expected 400 for SSRF URL {bad_url}, got {st}: {body}"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


# ---------------------------------------------------------------------------
# SA-03: .eext Panel & Dev WebSocket Hardening
# ---------------------------------------------------------------------------

def test_sa03_extension_no_default_hot_reload_or_new_function() -> None:
    panel_html = (REPO_ROOT / "eda-extension" / "iframe" / "panel.html").read_text(encoding="utf-8")
    panel_js = (REPO_ROOT / "eda-extension" / "iframe" / "panel.bundle.js").read_text(encoding="utf-8")
    assert "new Function(" not in panel_html
    assert "new Function(" not in panel_js
    assert "dev_hot=1" in panel_js
    assert "nohot=1" not in panel_html
    assert "nohot=1" not in panel_js

    dev_ts = (REPO_ROOT / "eda-extension" / "build" / "dev.ts").read_text(encoding="utf-8")
    assert "host: '127.0.0.1'" in dev_ts


# ---------------------------------------------------------------------------
# SA-04: Artifact Escaping (VBA, Python, HTML/CSV)
# ---------------------------------------------------------------------------

def test_sa04_generated_artifacts_escape_untrusted_metadata(tmp_path: Path) -> None:
    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8"))
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))

    evil_name = 'Proj\nSub Evil()\nMsgBox "x"\n"""\n</script><script>alert(1)</script>'
    evil_net = '=CMD|"/C calc"!A0\n\'inject</script><script>alert(1)</script>'
    dut_evil = dut.model_copy(deep=True, update={"project_name": evil_name})
    plan_evil = plan.model_copy(deep=True)
    plan_evil.probes[0].net = evil_net

    params = JigParams(margin_mm=8.0, enclosure_mode=False)
    cad = export_cad_outputs(dut_evil, plan_evil, tmp_path / "cad", params)
    sw = export_solidworks_bundle(dut_evil, plan_evil, cad, tmp_path / "sw", params)
    vba_text = Path(sw["vba_macro"]).read_text(encoding="utf-8")
    assert "\nSub Evil()" not in vba_text
    assert '""x""' in vba_text

    runner = generate_test_script(dut_evil, plan_evil, tmp_path / "test_runner.py")
    runner_src = runner.read_text(encoding="utf-8")
    ast.parse(runner_src)
    proc = subprocess.run(
        [sys.executable, str(runner), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    pinout = export_pinout_json(plan_evil, tmp_path / "pinout.json")
    html_path = generate_html_report(dut_evil, plan_evil, tmp_path / "report.html", pinout_data=pinout)
    html_text = html_path.read_text(encoding="utf-8")
    assert "</script><script>alert(1)</script>" not in html_text
    assert "\\u003c/script\\u003e" in html_text
    assert "function csvCell(" in html_text


# ---------------------------------------------------------------------------
# SA-05: eda_cli allowlist, MCP surface, DUT PCB delete guard
# ---------------------------------------------------------------------------

def test_sa05_cli_allowlist_mcp_and_delete_guard() -> None:
    with pytest.raises(LcedaCliError) as exc_info:
        detect_eda_cli(sys.executable)
    assert exc_info.value.code == "INVALID_CLI_EXECUTABLE"

    tools = getattr(mcp_server.mcp, "_tool_manager")._tools
    assert len(tools) == 14
    for name, fn in (
        ("extract_dut", mcp_server.extract_dut),
        ("generate_carrier_pcb_tool", mcp_server.generate_carrier_pcb_tool),
        ("sync_dxf_tool", mcp_server.sync_dxf_tool),
        ("generate_native_shell_tool", mcp_server.generate_native_shell_tool),
    ):
        assert "eda_cli" not in inspect.signature(fn).parameters, f"{name} must not expose eda_cli"

    dut = DutIR.model_validate_json((TC01_DIR / "dut_ir.json").read_text(encoding="utf-8")).model_copy(
        update={"pcb_uuid": "dut-pcb-uuid-123"}
    )
    plan = ProbePlan.model_validate_json((TC01_DIR / "probe_plan.json").read_text(encoding="utf-8"))
    _, carrier_args = prepare_carrier_pcb_args(dut, plan)
    assert carrier_args["dutPcbUuid"] == "dut-pcb-uuid-123"
    dxf_args = prepare_dxf_clone_args(dut)
    assert dxf_args["dutPcbUuid"] == "dut-pcb-uuid-123"
    assert "REFUSE_DELETE_DUT_PCB" in _GEN_CARRIER_PCB_JS
    assert "REFUSE_DELETE_DUT_PCB" in _LIVE_SYNC_CLONE_JS
    panel_js = (REPO_ROOT / "eda-extension" / "iframe" / "panel.bundle.js").read_text(encoding="utf-8")
    assert panel_js.count("REFUSE_DELETE_DUT_PCB") >= 2


# ---------------------------------------------------------------------------
# SA-06: Zip Bomb, Bounded Read & Cross-Host Redirect Credential Stripping
# ---------------------------------------------------------------------------

def test_sa06_zip_bomb_and_net_guard(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.epro"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.epru", b"A" * (52 * 1024 * 1024))
    with pytest.raises(LcedaCliError) as exc_info:
        extract_from_eprj3(bomb)
    assert exc_info.value.code == "ARCHIVE_TOO_LARGE"

    # read_bounded rejects oversized stream
    with pytest.raises(ValueError, match="上限"):
        read_bounded(io.BytesIO(b"X" * 2048), 1024)

    # Redirect strips Authorization cross-host and blocks SSRF targets
    handler = _SafeRedirectHandler(allow_private=False, resolve_dns=False)
    req = urllib.request.Request(
        "https://api.example/start",
        headers={"Authorization": "Bearer secret", "Cookie": "sid=1"},
    )
    redirected = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.other.example/file.glb")
    assert redirected is not None
    assert "Authorization" not in redirected.headers
    assert "Cookie" not in redirected.headers

    with pytest.raises(ValueError):
        handler.redirect_request(req, None, 302, "Found", {}, "file:///etc/passwd")
    with pytest.raises(ValueError):
        validate_http_url("http://169.254.169.254/latest/meta-data/", allow_private=True, resolve_dns=False)
    with mock.patch("jigcraft.net_guard._resolve_host_ips", return_value=[]):
        with pytest.raises(ValueError):
            validate_http_url("https://unresolvable.example/", allow_private=False, resolve_dns=True)
